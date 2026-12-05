"""Create a filtered source archive for remote Runpod execution."""

from __future__ import annotations

import tarfile
from typing import TYPE_CHECKING

from pathspec import PathSpec

from runpod_cli.errors import SubmissionError

if TYPE_CHECKING:
    from pathlib import Path

    from pathspec import Pattern

_PROTECTED_EXCLUDES = PathSpec.from_lines(
    "gitignore",
    (
        ".git/",
        ".env",
        ".env.*",
        "**/.env",
        "**/.env.*",
        "*.pem",
        "**/*.pem",
        "*.key",
        "**/*.key",
        ".ssh/",
        ".aws/",
    ),
)
_DEFAULT_EXCLUDES = (
    ".venv/",
    "venv/",
    "env/",
    "__pycache__/",
    ".pytest_cache/",
    ".ruff_cache/",
    ".mypy_cache/",
    ".tox/",
    ".nox/",
    "dist/",
    "build/",
    "*.egg-info/",
    "runpod-output/",
    "runpod-output-logs/",
)


def build_source_archive(project_dir: Path, archive_path: Path) -> Path:
    """Archive project files, applying `.runpodignore` and safe default exclusions.

    Returns:
        The created gzip-compressed tar archive.

    Raises:
        SubmissionError: If the project directory is invalid or cannot be archived.
    """
    root = project_dir.resolve()
    if not root.is_dir():
        message = f"Project directory does not exist: {project_dir}"
        raise SubmissionError(message)
    if not (root / "pyproject.toml").is_file():
        message = f"Project directory has no pyproject.toml: {root}"
        raise SubmissionError(message)

    ignore_file = root / ".runpodignore"
    patterns = ignore_file.read_text(encoding="utf-8").splitlines() if ignore_file.is_file() else []
    project_excludes = PathSpec.from_lines("gitignore", [*_DEFAULT_EXCLUDES, *patterns])

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _write_archive(root, archive_path, project_excludes)
    except (OSError, tarfile.TarError) as error:
        message = f"Could not package project source from {root}: {error}"
        raise SubmissionError(message) from error
    return archive_path


def _write_archive(
    root: Path,
    archive_path: Path,
    project_excludes: PathSpec[Pattern],
) -> None:
    with tarfile.open(archive_path, "w:gz") as archive:
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if _is_excluded(relative, is_directory=path.is_dir(), project_excludes=project_excludes):
                continue
            if path.is_symlink() and not _symlink_stays_in_project(path, root):
                continue
            archive.add(path, arcname=relative, recursive=False)


def _is_excluded(
    relative: str,
    *,
    is_directory: bool,
    project_excludes: PathSpec[Pattern],
) -> bool:
    candidate = f"{relative}/" if is_directory else relative
    return _PROTECTED_EXCLUDES.match_file(candidate) or project_excludes.match_file(candidate)


def _symlink_stays_in_project(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=True).relative_to(root)
    except (OSError, ValueError):
        return False
    return True

"""Create a filtered source archive for remote Runpod execution."""

from __future__ import annotations

import logging
import tarfile
from typing import TYPE_CHECKING

from pathspec import PathSpec

from runpod_cli.errors import SubmissionError

if TYPE_CHECKING:
    from pathlib import Path

    from pathspec import Pattern

logger = logging.getLogger(__name__)

DEFAULT_RUNPODIGNORE = """# Files omitted from the source snapshot uploaded to Runpod.
# Review and edit these patterns for this project; this file is authoritative.

# Credentials and local configuration
.env*
**/.env*
.ssh/
.aws/
*.pem
**/*.pem
*.key
**/*.key
id_rsa
id_ed25519
*.p12
*.pfx

# Version control and local Python environments
.git/
.venv/
venv/
env/

# Caches and generated files
**/__pycache__/
.pytest_cache/
.ruff_cache/
.mypy_cache/
.tox/
.nox/
dist/
build/
*.egg-info/
runpod-output/
runpod-output-logs/
"""


def ensure_runpodignore(project_dir: Path) -> Path:
    """Create the default `.runpodignore` if the project does not have one.

    Returns:
        The project's ignore file, preserving any existing contents.

    Raises:
        SubmissionError: If the project directory is invalid or the file cannot be created.
    """
    root = project_dir.resolve()
    if not root.is_dir():
        message = f"Project directory does not exist: {project_dir}"
        raise SubmissionError(message)
    ignore_file = root / ".runpodignore"
    try:
        with ignore_file.open("x", encoding="utf-8") as file:
            file.write(DEFAULT_RUNPODIGNORE)
        logger.info(
            "📦 [cyan]Created %s with default source exclusions[/cyan]; review or customize it for future submissions.",
            ignore_file,
        )
    except FileExistsError:
        if not ignore_file.is_file():
            message = f"Project ignore path is not a file: {ignore_file}"
            raise SubmissionError(message) from None
    except OSError as error:
        message = f"Could not create default ignore file {ignore_file}: {error}"
        raise SubmissionError(message) from error
    return ignore_file


def build_source_archive(project_dir: Path, archive_path: Path) -> Path:
    """Archive project files, applying only the project's `.runpodignore` patterns.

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

    ignore_file = ensure_runpodignore(root)
    try:
        patterns = ignore_file.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        message = f"Could not read project ignore file {ignore_file}: {error}"
        raise SubmissionError(message) from error
    project_excludes = PathSpec.from_lines("gitignore", patterns)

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
    return project_excludes.match_file(candidate)


def _symlink_stays_in_project(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=True).relative_to(root)
    except (OSError, ValueError):
        return False
    return True

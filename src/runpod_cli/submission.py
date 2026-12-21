"""Shared local project preparation for Runpod submission workflows."""

from __future__ import annotations

import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from runpod_cli.errors import SubmissionInputError
from runpod_cli.source import build_source_archive

if TYPE_CHECKING:
    from collections.abc import Generator


@dataclass(frozen=True, slots=True)
class PreparedProject:
    """Validated project files whose source archive is live in a temp directory."""

    project_dir: Path
    source_archive_path: Path
    bootstrap_script_path: Path


def validate_project_artifacts(source_archive: Path, bootstrap_script: Path) -> None:
    """Validate the files consumed by either remote runner.

    Raises:
        SubmissionInputError: The source archive or bootstrap script is missing.
    """
    for label, path in (("Source archive", source_archive), ("Bootstrap script", bootstrap_script)):
        if not path.is_file():
            message = f"{label} does not exist: {path}"
            raise SubmissionInputError(message)


@contextmanager
def prepare_project(project_dir: Path, bootstrap_script: Path | None = None) -> Generator[PreparedProject, None, None]:
    """Validate and package project inputs for either submission workflow.

    Yields:
        Project paths and a source archive that remain valid inside the context.

    Raises:
        SubmissionInputError: The project or bootstrap script is missing.
    """
    project_root = project_dir.resolve()
    if not (project_root / "pyproject.toml").is_file():
        message = f"project directory has no pyproject.toml: {project_root}"
        raise SubmissionInputError(message)
    bootstrap_path = (bootstrap_script or project_root / "runpod_bootstrap.sh").resolve()
    if not bootstrap_path.is_file():
        message = f"no bootstrap script found at {bootstrap_path}; create project-root runpod_bootstrap.sh"
        raise SubmissionInputError(message)
    with tempfile.TemporaryDirectory(prefix="runpod-submit-") as temp_dir:
        source_archive_path = build_source_archive(project_root, Path(temp_dir) / "project.tar.gz")
        validate_project_artifacts(source_archive_path, bootstrap_path)
        yield PreparedProject(project_root, source_archive_path, bootstrap_path)

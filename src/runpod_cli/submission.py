"""Shared local project preparation for Runpod submission workflows."""

from __future__ import annotations

import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from runpod_cli.errors import SubmissionInputError
from runpod_cli.options import (
    DEFAULT_REMOTE_OUTPUT_DIR,
    DEFAULT_REMOTE_STAGING_DIR,
    DEFAULT_REMOTE_WORKDIR,
    SubmissionOptions,
)
from runpod_cli.source import build_source_archive

if TYPE_CHECKING:
    from collections.abc import Generator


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
def prepare_submission(  # ruff: ignore[too-many-parameters] - mode-specific options share one result type and default cleanly.
    project_dir: Path,
    image_ref: str,
    gpu_type_id: str,
    *,
    bootstrap_script: Path | None = None,
    template_id: str | None = None,
    output_dir: Path = Path("runpod-output"),
    remote_output_dir: PurePosixPath = DEFAULT_REMOTE_OUTPUT_DIR,
    remote_staging_dir: PurePosixPath = DEFAULT_REMOTE_STAGING_DIR,
    remote_workdir: PurePosixPath = DEFAULT_REMOTE_WORKDIR,
    container_disk_gb: int = 50,
    startup_timeout_seconds: float | None = None,
    poll_interval_seconds: float = 2,
) -> Generator[SubmissionOptions, None, None]:
    """Prepare one common options object for either submission workflow.

    Yields:
        Shared options and a source archive that remain valid inside the context.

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
        yield SubmissionOptions(
            project_dir=project_root,
            source_archive_path=source_archive_path,
            bootstrap_script_path=bootstrap_path,
            image_ref=image_ref,
            gpu_type_id=gpu_type_id,
            template_id=template_id,
            output_dir=output_dir,
            remote_output_dir=remote_output_dir,
            remote_staging_dir=remote_staging_dir,
            remote_workdir=remote_workdir,
            container_disk_gb=container_disk_gb,
            startup_timeout_seconds=startup_timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )

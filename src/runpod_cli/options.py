"""Shared options for Runpod submission components."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

DEFAULT_REMOTE_STAGING_DIR = PurePosixPath("/runpod-cli-staging")
DEFAULT_REMOTE_WORKDIR = PurePosixPath("/runpod-cli-project")


@dataclass(frozen=True, slots=True)
class ProjectSubmissionOptions:
    """Inputs shared by attached and detached project submissions."""

    project_dir: Path
    source_archive_path: Path
    bootstrap_script_path: Path
    image_ref: str
    gpu_type_id: str
    container_disk_gb: int


@dataclass(frozen=True, slots=True)
class SubmissionOptions(ProjectSubmissionOptions):
    """Immutable configuration for one attached SSH bootstrap run."""

    template_id: str | None
    output_dir: Path
    remote_output_dir: PurePosixPath
    remote_staging_dir: PurePosixPath = DEFAULT_REMOTE_STAGING_DIR
    remote_workdir: PurePosixPath = DEFAULT_REMOTE_WORKDIR
    startup_timeout_seconds: float | None = None
    poll_interval_seconds: float = 2

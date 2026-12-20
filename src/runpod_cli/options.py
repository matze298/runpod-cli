"""Shared options for Runpod submission components."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

DEFAULT_REMOTE_STAGING_DIR = PurePosixPath("/runpod-cli-staging")
DEFAULT_REMOTE_WORKDIR = PurePosixPath("/runpod-cli-project")


@dataclass(frozen=True, slots=True)
class SubmissionOptions:
    """Immutable configuration for one remote bootstrap run."""

    project_dir: Path
    source_archive_path: Path
    bootstrap_script_path: Path
    image_ref: str
    template_id: str | None
    gpu_type_id: str
    output_dir: Path
    remote_output_dir: PurePosixPath
    remote_staging_dir: PurePosixPath = DEFAULT_REMOTE_STAGING_DIR
    remote_workdir: PurePosixPath = DEFAULT_REMOTE_WORKDIR
    container_disk_gb: int = 50
    startup_timeout_seconds: float | None = None
    poll_interval_seconds: float = 2

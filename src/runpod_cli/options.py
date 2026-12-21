"""Shared options for Runpod submission components."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

DEFAULT_REMOTE_STAGING_DIR = PurePosixPath("/runpod-cli-staging")
DEFAULT_REMOTE_WORKDIR = PurePosixPath("/runpod-cli-project")
DEFAULT_REMOTE_OUTPUT_DIR = PurePosixPath("/runpod-outputs")


@dataclass(frozen=True, slots=True)
class SubmissionOptions:
    """Common options for both modes, with attached-only fields defaulted for detached runs."""

    project_dir: Path
    source_archive_path: Path
    bootstrap_script_path: Path
    image_ref: str
    gpu_type_id: str
    template_id: str | None = None
    output_dir: Path = Path("runpod-output")
    remote_output_dir: PurePosixPath = DEFAULT_REMOTE_OUTPUT_DIR
    remote_staging_dir: PurePosixPath = DEFAULT_REMOTE_STAGING_DIR
    remote_workdir: PurePosixPath = DEFAULT_REMOTE_WORKDIR
    container_disk_gb: int = 50
    startup_timeout_seconds: float | None = None
    poll_interval_seconds: float = 2

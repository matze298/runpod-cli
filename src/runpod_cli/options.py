"""Shared options for Runpod submission components."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class SubmissionOptions:
    """Project and Pod settings for one detached submission."""

    project_dir: Path
    source_archive_path: Path
    bootstrap_script_path: Path
    image_ref: str
    gpu_type_id: str
    container_disk_gb: int = 50
    experiment: str | None = None
    experiment_config_path: Path | None = None
    dataset_selector: str | None = None
    dataset_prefix: str | None = None

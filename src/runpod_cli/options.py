"""Shared options for Runpod submission components."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from runpod_cli.errors import SubmissionInputError

if TYPE_CHECKING:
    from collections.abc import Mapping


def resolve_experiment_config_path(
    project_dir: Path,
    experiment_config_path: Path | None,
    environment: Mapping[str, str],
) -> Path:
    """Resolve the project file that defines named experiment settings.

    Returns:
        The resolved experiment config file path.

    Raises:
        SubmissionInputError: The selected file is missing or outside the project.
    """
    project_root = project_dir.resolve()
    selected_path = experiment_config_path or Path(environment.get("RUNPOD_CONFIG") or "runpod.yaml")
    resolved_path = (project_root / selected_path).resolve()
    if not resolved_path.is_relative_to(project_root) or not resolved_path.is_file():
        msg = f"Experiment config must be a file inside the project: {selected_path}"
        raise SubmissionInputError(msg)
    return resolved_path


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

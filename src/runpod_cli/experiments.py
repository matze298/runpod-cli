"""Load named experiment settings from a project ``runpod.yaml`` file."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import yaml
from pydantic import BaseModel, Field, ValidationError

from runpod_cli.errors import SubmissionInputError
from runpod_cli.runpod.config import validate_compute

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class ExperimentConfig:
    """Settings for one named project experiment."""

    name: str
    config_path: Path
    image_ref: str | None
    gpu_type_id: str | None
    container_disk_gb: int
    max_runtime_minutes: int


class _ExperimentDefaults(BaseModel):
    image: str | None = None
    gpu: str | None = None
    container_disk_gb: int = Field(default=50, ge=1)
    max_runtime_minutes: int = Field(default=360, ge=1)


class _ExperimentProfile(_ExperimentDefaults):
    config: str


class _RunpodConfig(BaseModel):
    defaults: _ExperimentDefaults = Field(default_factory=_ExperimentDefaults)
    experiments: dict[str, _ExperimentProfile]


def load_experiment(project_dir: Path, experiment: str) -> ExperimentConfig:
    """Load one named experiment and resolve its training config file.

    Returns:
        The settings for the selected experiment.

    Raises:
        SubmissionInputError: The project config or selected training config is invalid.
    """
    project_root = project_dir.resolve()
    path = project_root / "runpod.yaml"
    try:
        document = _RunpodConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeError, yaml.YAMLError, ValidationError) as error:
        msg = f"Could not read experiment configuration: {error}"
        raise SubmissionInputError(msg) from error

    profile = document.experiments.get(experiment)
    if profile is None:
        msg = f"Experiment not found in runpod.yaml: {experiment}"
        raise SubmissionInputError(msg)
    settings = document.defaults.model_dump() | profile.model_dump(exclude_unset=True)
    config = profile.config

    config_path = (project_root / config).resolve()
    if not config_path.is_relative_to(project_root) or not config_path.is_file():
        msg = f"Experiment config must be a file inside the project: {config}"
        raise SubmissionInputError(msg)

    return ExperimentConfig(
        name=experiment,
        config_path=config_path,
        image_ref=settings["image"],
        gpu_type_id=settings["gpu"],
        container_disk_gb=settings["container_disk_gb"],
        max_runtime_minutes=settings["max_runtime_minutes"],
    )


def resolve_experiment_values(  # ruff: ignore[too-many-parameters] - these are the four submit CLI overrides.
    config: ExperimentConfig,
    environment: Mapping[str, str],
    *,
    image: str | None = None,
    gpu_type: str | None = None,
    container_disk_gb: int | None = None,
    max_runtime_minutes: int | None = None,
) -> ExperimentConfig:
    """Apply CLI overrides and environment fallbacks to one experiment.

    Returns:
        The settings ready for Pod submission.

    Raises:
        SubmissionInputError: Required compute settings are missing or invalid.
    """
    image_ref = image or config.image_ref or environment.get("RUNPOD_IMAGE")
    gpu_id = gpu_type or config.gpu_type_id or environment.get("RUNPOD_GPU_TYPE")
    if not image_ref or not gpu_id:
        msg = "Set image and gpu in runpod.yaml or provide RUNPOD_IMAGE and RUNPOD_GPU_TYPE."
        raise SubmissionInputError(msg)

    disk = config.container_disk_gb if container_disk_gb is None else container_disk_gb
    runtime = config.max_runtime_minutes if max_runtime_minutes is None else max_runtime_minutes
    validate_compute(image_ref, gpu_id)

    return ExperimentConfig(
        name=config.name,
        config_path=config.config_path,
        image_ref=image_ref,
        gpu_type_id=gpu_id,
        container_disk_gb=disk,
        max_runtime_minutes=runtime,
    )

"""Load named experiment settings from a project ``runpod.yaml`` file."""

from __future__ import annotations

from pathlib import Path  # ruff: ignore[typing-only-standard-library-import] - Pydantic needs this annotation at runtime.
from typing import TYPE_CHECKING

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from runpod_cli.errors import SubmissionInputError
from runpod_cli.runpod.config import validate_compute

if TYPE_CHECKING:
    from collections.abc import Mapping


class ExperimentConfig(BaseModel):
    """Validated settings for one named project experiment."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    config_path: Path
    image_ref: str | None = Field(default=None, alias="image")
    gpu_type_id: str | None = Field(default=None, alias="gpu")
    container_disk_gb: int = Field(default=50, ge=1)
    max_runtime_minutes: int = Field(default=360, ge=1)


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
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        msg = f"Could not read experiment configuration: {error}"
        raise SubmissionInputError(msg) from error

    experiments = document.get("experiments", {})
    if experiment not in experiments:
        msg = f"Experiment not found in runpod.yaml: {experiment}"
        raise SubmissionInputError(msg)
    settings = document.get("defaults", {}) | experiments[experiment]
    config = settings.pop("config", None)
    if not isinstance(config, str):
        msg = f"Experiment {experiment} requires a config path."
        raise SubmissionInputError(msg)

    config_path = (project_root / config).resolve()
    if not config_path.is_relative_to(project_root) or not config_path.is_file():
        msg = f"Experiment config must be a file inside the project: {config}"
        raise SubmissionInputError(msg)

    settings.update(name=experiment, config_path=config_path)
    try:
        return ExperimentConfig.model_validate(settings)
    except ValidationError as error:
        msg = f"Invalid settings for experiment {experiment}: {error}"
        raise SubmissionInputError(msg) from error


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

    validate_compute(image_ref, gpu_id)
    values = config.model_dump(by_alias=True)
    values.update(
        image=image_ref,
        gpu=gpu_id,
        container_disk_gb=config.container_disk_gb if container_disk_gb is None else container_disk_gb,
        max_runtime_minutes=config.max_runtime_minutes if max_runtime_minutes is None else max_runtime_minutes,
    )
    try:
        return ExperimentConfig.model_validate(values)
    except ValidationError as error:
        msg = f"Invalid experiment overrides: {error}"
        raise SubmissionInputError(msg) from error

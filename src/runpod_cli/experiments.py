"""Load named experiment settings from a project ``runpod.yaml`` file."""

from __future__ import annotations

from pathlib import Path  # ruff: ignore[typing-only-standard-library-import] - Pydantic needs this annotation at runtime.
from typing import TYPE_CHECKING, Annotated

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from runpod_cli.errors import SubmissionInputError

if TYPE_CHECKING:
    from collections.abc import Mapping


class ExperimentConfig(BaseModel):
    """Validated settings for one named project experiment."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    config_path: Path = Field(alias="config")
    image_ref: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r".+@sha256:[0-9a-f]{64}")] = Field(
        alias="image"
    )
    gpu_type_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = Field(alias="gpu")
    container_disk_gb: int = Field(default=50, ge=1)
    max_runtime_minutes: int = Field(default=360, ge=1)


def load_experiment(  # ruff: ignore[too-many-parameters] - these are the CLI and environment values for profile resolution.
    project_dir: Path,
    experiment: str,
    environment: Mapping[str, str],
    *,
    image: str | None = None,
    gpu_type: str | None = None,
    container_disk_gb: int | None = None,
    max_runtime_minutes: int | None = None,
) -> ExperimentConfig:
    """Load one named experiment and resolve its training config file.

    Returns:
        The settings for the selected experiment.

    Raises:
        SubmissionInputError: The project config or selected training config is invalid.
    """
    project_root = project_dir.resolve()
    try:
        document = yaml.safe_load((project_root / "runpod.yaml").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        msg = f"Could not read experiment configuration: {error}"
        raise SubmissionInputError(msg) from error

    settings = document.get("defaults", {}) | document.get("experiments", {}).get(experiment, {})
    settings.update(
        name=experiment,
        image=image or settings.get("image") or environment.get("RUNPOD_IMAGE"),
        gpu=gpu_type or settings.get("gpu") or environment.get("RUNPOD_GPU_TYPE"),
    )
    if container_disk_gb is not None:
        settings["container_disk_gb"] = container_disk_gb
    if max_runtime_minutes is not None:
        settings["max_runtime_minutes"] = max_runtime_minutes

    try:
        config = ExperimentConfig.model_validate(settings)
    except ValidationError as error:
        msg = f"Invalid settings for experiment {experiment}: {error}"
        raise SubmissionInputError(msg) from error

    config_path = (project_root / config.config_path).resolve()
    if not config_path.is_relative_to(project_root) or not config_path.is_file():
        msg = f"Experiment config must be a file inside the project: {config.config_path}"
        raise SubmissionInputError(msg)
    return config.model_copy(update={"config_path": config_path})

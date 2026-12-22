"""Load named experiment settings from a project experiment config file."""

from __future__ import annotations

from pathlib import (
    Path,
    PurePosixPath,
)
from typing import TYPE_CHECKING, Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from runpod_cli.errors import SubmissionInputError

if TYPE_CHECKING:
    from collections.abc import Mapping


class DatasetSettings(BaseModel):
    """Independent provider and location settings for experiment input data."""

    provider: Literal["r2"] = "r2"
    selector: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    prefix: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    bucket: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None = None

    @field_validator("selector", "prefix")
    @classmethod
    def require_relative_path(cls, value: str) -> str:
        """Keep the R2 dataset prefix and selection relative.

        Returns:
            The validated path.

        Raises:
            ValueError: The path is absolute or contains a parent component.
        """
        path = PurePosixPath(value)
        if path.is_absolute() or ".." in path.parts:
            msg = "Dataset prefix and selector must be relative paths."
            raise ValueError(msg)
        return value

    @field_validator("prefix")
    @classmethod
    def keep_run_objects_out_of_datasets(cls, value: str) -> str:
        """Keep dataset configuration outside the run object namespace.

        Returns:
            The validated prefix.

        Raises:
            ValueError: The prefix selects run metadata.
        """
        prefix = value.strip().rstrip("/")
        if prefix == "runs" or prefix.startswith("runs/"):
            msg = "Dataset prefix must stay outside runs/."
            raise ValueError(msg)
        return value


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
    dataset: DatasetSettings | None = None


def load_experiment(  # ruff: ignore[too-many-parameters] - these are the CLI and environment values for profile resolution.
    project_dir: Path,
    experiment: str,
    environment: Mapping[str, str],
    *,
    experiment_config_path: Path,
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
    document = yaml.safe_load(experiment_config_path.read_text(encoding="utf-8"))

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

    config = ExperimentConfig.model_validate(settings)

    config_path = (project_root / config.config_path).resolve()
    if not config_path.is_relative_to(project_root) or not config_path.is_file():
        msg = f"Experiment config must be a file inside the project: {config.config_path}"
        raise SubmissionInputError(msg)
    return config.model_copy(update={"config_path": config_path})

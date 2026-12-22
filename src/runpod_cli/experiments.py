"""Project-local repeatable experiment configuration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import yaml
from yaml.constructor import ConstructorError
from yaml.resolver import BaseResolver

from runpod_cli.errors import SubmissionInputError
from runpod_cli.runpod.config import validate_compute, validate_container_disk

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


_INFRA_KEYS = {"image", "gpu", "container_disk_gb", "max_runtime_minutes", "dataset"}


@dataclass(frozen=True, slots=True)
class ExperimentConfig:
    """Resolved project experiment settings."""

    name: str
    project_config_path: Path
    config_path: Path
    image_ref: str | None
    gpu_type_id: str | None
    container_disk_gb: int
    max_runtime_minutes: int
    dataset: str | None


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate keys."""


def _construct_unique_mapping(
    loader: _UniqueKeyLoader,
    node: yaml.MappingNode,
    deep: bool = False,  # ruff: ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default] - PyYAML constructor signature.
) -> dict[object, object]:
    mapping: dict[object, object] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            message = f"duplicate YAML key {key!r}"
            raise ConstructorError(None, None, message, key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


def _mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        msg = f"{label} must be a mapping with string keys."
        raise SubmissionInputError(msg)
    return cast("dict[str, object]", value)


def _settings(value: object, label: str, *, allow_config: bool = False) -> dict[str, object]:
    settings = _mapping(value, label)
    allowed = _INFRA_KEYS | ({"config"} if allow_config else set())
    unknown = set(settings) - allowed
    if unknown:
        msg = f"Unknown {label} setting: {', '.join(sorted(unknown))}."
        raise SubmissionInputError(msg)
    return settings


def load_experiment(project_dir: Path, experiment: str) -> ExperimentConfig:  # ruff: ignore[complex-structure, too-many-locals, too-many-statements] - keep schema errors close to the fields they identify.
    """Read and validate one named experiment from ``runpod.yaml``.

    Returns:
        The validated project settings and downstream config path.

    Raises:
        SubmissionInputError: The file, schema, profile, or config path is invalid.
    """
    path = (project_dir / "runpod.yaml").resolve()
    if not path.is_file():
        msg = f"Experiment configuration not found: {path}"
        raise SubmissionInputError(msg)
    try:
        document = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)  # ruff: ignore[unsafe-yaml-load] - custom loader subclasses SafeLoader and rejects duplicate keys.
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        msg = f"Could not read experiment configuration: {error}"
        raise SubmissionInputError(msg) from error
    root = _mapping(document, "runpod.yaml")
    if set(root) != {"defaults", "experiments"}:
        msg = "runpod.yaml must contain only defaults and experiments."
        raise SubmissionInputError(msg)
    defaults = _settings(root["defaults"], "defaults")
    profiles = _mapping(root["experiments"], "experiments")
    if experiment not in profiles:
        msg = f"Experiment not found in runpod.yaml: {experiment}"
        raise SubmissionInputError(msg)
    profile = _settings(profiles[experiment], f"experiment {experiment}", allow_config=True)
    relative_config = profile.pop("config", None)
    if not isinstance(relative_config, str) or not relative_config.strip():
        msg = f"Experiment {experiment} requires a config path."
        raise SubmissionInputError(msg)
    project_root = project_dir.resolve()
    config_path = (project_root / relative_config).resolve()
    if not config_path.is_relative_to(project_root) or not config_path.is_file():
        msg = f"Experiment config must be an existing file inside the project: {relative_config}"
        raise SubmissionInputError(msg)
    settings = defaults | profile
    disk = settings.get("container_disk_gb", 50)
    runtime = settings.get("max_runtime_minutes", 360)
    dataset = settings.get("dataset")
    image = settings.get("image")
    gpu = settings.get("gpu")
    if type(disk) is not int or disk < 1:
        msg = "container_disk_gb must be a positive integer."
        raise SubmissionInputError(msg)
    if type(runtime) is not int or runtime < 1:
        msg = "max_runtime_minutes must be a positive integer."
        raise SubmissionInputError(msg)
    if dataset is not None and (not isinstance(dataset, str) or not dataset.strip()):
        msg = "dataset must be a non-empty object key or trailing-slash prefix."
        raise SubmissionInputError(msg)
    if image is not None and not isinstance(image, str):
        msg = "image must be a string."
        raise SubmissionInputError(msg)
    if gpu is not None and not isinstance(gpu, str):
        msg = "gpu must be a string."
        raise SubmissionInputError(msg)
    if image and gpu:
        validate_compute(image, gpu)
    validate_container_disk(disk)
    return ExperimentConfig(experiment, path, config_path, image, gpu, disk, runtime, dataset)


def resolve_experiment_values(  # ruff: ignore[too-many-parameters] - explicit command overrides mirror public CLI options.
    config: ExperimentConfig,
    environment: Mapping[str, str],
    *,
    image: str | None = None,
    gpu_type: str | None = None,
    container_disk_gb: int | None = None,
    max_runtime_minutes: int | None = None,
) -> ExperimentConfig:
    """Apply CLI, environment and built-in values to a loaded experiment.

    Returns:
        A complete configuration ready for Pod submission.

    Raises:
        SubmissionInputError: Required compute settings are missing or invalid.
    """
    image_ref = image or config.image_ref or environment.get("RUNPOD_IMAGE")
    gpu_id = gpu_type or config.gpu_type_id or environment.get("RUNPOD_GPU_TYPE")
    disk = container_disk_gb if container_disk_gb is not None else config.container_disk_gb
    runtime = max_runtime_minutes if max_runtime_minutes is not None else config.max_runtime_minutes
    if not image_ref or not gpu_id:
        msg = "Set image and gpu in runpod.yaml or provide RUNPOD_IMAGE and RUNPOD_GPU_TYPE."
        raise SubmissionInputError(msg)
    validate_compute(image_ref, gpu_id)
    validate_container_disk(disk)
    if runtime < 1:
        msg = "Maximum runtime must be positive."
        raise SubmissionInputError(msg)
    return ExperimentConfig(
        config.name, config.project_config_path, config.config_path, image_ref, gpu_id, disk, runtime, config.dataset
    )

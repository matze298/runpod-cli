"""Tests for project experiment configuration."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from runpod_cli.errors import SubmissionInputError
from runpod_cli.experiments import load_experiment
from runpod_cli.options import resolve_experiment_config_path
from runpod_cli.storage.settings import OutputStorageSettings


def test_load_experiment_resolves_project_settings_and_config(tmp_path: Path) -> None:
    """Resolve profile settings and explicit overrides."""
    # GIVEN a project with an experiment profile
    (tmp_path / "experiments").mkdir()
    (tmp_path / "experiments" / "small.yaml").write_text("steps: 3\n", encoding="utf-8")
    (tmp_path / "runpod.yaml").write_text(
        "defaults:\n  image: image@sha256:" + "a" * 64 + "\n  gpu: gpu-a\n"
        "experiments:\n  trial:\n    config: experiments/small.yaml\n    container_disk_gb: 80\n",
        encoding="utf-8",
    )

    # WHEN the profile is loaded
    experiment = load_experiment(
        tmp_path,
        "trial",
        {"RUNPOD_IMAGE": "image@sha256:" + "b" * 64, "RUNPOD_GPU_TYPE": "gpu-env"},
        experiment_config_path=resolve_experiment_config_path(tmp_path, None, {}),
        container_disk_gb=120,
        max_runtime_minutes=30,
    )

    # THEN infra and downstream configuration are available
    assert experiment.name == "trial"
    assert experiment.image_ref == "image@sha256:" + "a" * 64
    assert experiment.gpu_type_id == "gpu-a"
    assert experiment.container_disk_gb == 120  # ruff: ignore[magic-value-comparison] - explicit disk override.
    assert experiment.config_path == tmp_path / "experiments" / "small.yaml"
    assert experiment.max_runtime_minutes == 30  # ruff: ignore[magic-value-comparison] - explicit runtime override.


def test_load_experiment_rejects_config_path_outside_project(tmp_path: Path) -> None:
    """Keep the selected training config inside the project directory."""
    # GIVEN a profile that points to an existing file outside its project
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "outside.yaml").touch()
    (project / "runpod.yaml").write_text(
        "defaults: {}\nexperiments:\n  trial:\n    config: ../outside.yaml\n", encoding="utf-8"
    )

    # WHEN that profile is loaded
    # THEN its config path is rejected
    with pytest.raises(SubmissionInputError, match="inside the project"):
        load_experiment(
            project,
            "trial",
            {"RUNPOD_IMAGE": "image@sha256:" + "a" * 64, "RUNPOD_GPU_TYPE": "gpu"},
            experiment_config_path=resolve_experiment_config_path(project, None, {}),
        )


def test_load_experiment_rejects_nonpositive_disk_size(tmp_path: Path) -> None:
    """Reject resource values that cannot be used to create a Pod."""
    # GIVEN a profile with an invalid disk size
    (tmp_path / "runpod.yaml").write_text(
        "defaults: {}\nexperiments:\n  trial:\n    config: config.yaml\n    container_disk_gb: 0\n", encoding="utf-8"
    )

    # WHEN the profile is loaded
    # THEN Pydantic reports the invalid resource setting
    with pytest.raises(ValidationError):
        load_experiment(
            tmp_path, "trial", {}, experiment_config_path=resolve_experiment_config_path(tmp_path, None, {})
        )


def test_load_experiment_keeps_dataset_and_output_storage_configs_separate(tmp_path: Path) -> None:
    """Resolve independent provider configs and default both providers to R2."""
    # GIVEN a profile with its own dataset bucket and selector
    (tmp_path / "training.yaml").touch()
    (tmp_path / "runpod.yaml").write_text(
        "defaults:\n  image: image@sha256:" + "a" * 64 + "\n  gpu: gpu\n"
        "experiments:\n  train:\n    config: training.yaml\n"
        "    dataset:\n      bucket: input-bucket\n      prefix: data\n      selector: v1/\n",
        encoding="utf-8",
    )

    # WHEN the profile is parsed
    settings = load_experiment(
        tmp_path, "train", {}, experiment_config_path=resolve_experiment_config_path(tmp_path, None, {})
    )

    # THEN input config defaults to R2 and keeps its bucket separate
    assert settings.dataset is not None
    assert settings.dataset.provider == "r2"
    assert settings.dataset.bucket == "input-bucket"


def test_output_storage_config_defaults_to_r2() -> None:
    """Use R2 as the default output provider."""
    # GIVEN the output config has no provider override
    settings = OutputStorageSettings.from_environment({"R2_OUTPUT_BUCKET": "outputs", "R2_DATASET_BUCKET": "inputs"})

    # WHEN its provider is read
    # THEN output storage defaults to R2
    assert settings.provider == "r2"
    assert settings.bucket == "outputs"


@pytest.mark.parametrize(
    ("config_option", "env_config", "expected_gpu"),
    [
        (None, None, "default"),
        (None, "configs/env.yaml", "environment"),
        ("configs/cli.yaml", "configs/env.yaml", "explicit"),
    ],
)
def test_load_experiment_selects_config_file(
    tmp_path: Path, config_option: str | None, env_config: str | None, expected_gpu: str
) -> None:
    """Choose the explicit config file, environment config file, or project default."""
    # GIVEN three registries and one project-relative training config
    (tmp_path / "configs").mkdir()
    training = tmp_path / "training.yaml"
    training.touch()
    for path, gpu in (
        ("runpod.yaml", "default"),
        ("configs/env.yaml", "environment"),
        ("configs/cli.yaml", "explicit"),
    ):
        (tmp_path / path).write_text(
            f"defaults:\n  gpu: {gpu}\nexperiments:\n  trial:\n    config: training.yaml\n",
            encoding="utf-8",
        )
    env = {"RUNPOD_IMAGE": "image@sha256:" + "a" * 64}
    if env_config is not None:
        env["RUNPOD_CONFIG"] = env_config

    # WHEN loading the profile with its selected config file
    experiment_config_path = resolve_experiment_config_path(
        tmp_path, Path(config_option) if config_option else None, env
    )
    experiment = load_experiment(tmp_path, "trial", env, experiment_config_path=experiment_config_path)

    # THEN precedence is respected and training paths remain project-relative
    assert experiment.gpu_type_id == expected_gpu
    assert experiment.config_path == training


def test_resolve_experiment_config_path_rejects_missing_file(tmp_path: Path) -> None:
    """An explicit missing config file must not silently fall back."""
    # GIVEN an existing default and a missing override
    (tmp_path / "runpod.yaml").touch()

    # WHEN the explicit config file is selected
    # THEN the missing file is reported
    with pytest.raises(SubmissionInputError, match=r"missing\.yaml"):
        resolve_experiment_config_path(tmp_path, Path("missing.yaml"), {})


def test_resolve_experiment_config_path_rejects_file_outside_project(tmp_path: Path) -> None:
    """Keep the experiment config file within the project too."""
    # GIVEN an existing config file outside the project
    project = tmp_path / "project"
    project.mkdir()
    experiment_config = tmp_path / "outside.yaml"
    experiment_config.touch()

    # WHEN the outside config file is selected
    # THEN its path is rejected
    with pytest.raises(SubmissionInputError, match="inside the project"):
        resolve_experiment_config_path(project, experiment_config, {})

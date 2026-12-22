"""Tests for project experiment configuration."""

from pathlib import Path

import pytest

from runpod_cli.errors import SubmissionInputError
from runpod_cli.experiments import load_experiment, resolve_experiment_values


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
    experiment = load_experiment(tmp_path, "trial")

    # THEN infra and downstream configuration are available
    assert experiment.name == "trial"
    assert experiment.image_ref == "image@sha256:" + "a" * 64
    assert experiment.gpu_type_id == "gpu-a"
    assert experiment.container_disk_gb == 80  # ruff: ignore[magic-value-comparison] - profile fixture's configured disk.
    assert experiment.config_path == tmp_path / "experiments" / "small.yaml"

    # WHEN explicit values and environment defaults are applied
    resolved = resolve_experiment_values(
        experiment,
        {"RUNPOD_IMAGE": "env@sha256:" + "b" * 64, "RUNPOD_GPU_TYPE": "gpu-env"},
        container_disk_gb=120,
        max_runtime_minutes=30,
    )

    # THEN command-line overrides win
    assert resolved.container_disk_gb == 120  # ruff: ignore[magic-value-comparison] - explicit disk override.
    assert resolved.max_runtime_minutes == 30  # ruff: ignore[magic-value-comparison] - explicit runtime override.
    assert resolved.gpu_type_id == "gpu-a"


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
        load_experiment(project, "trial")


def test_load_experiment_rejects_nonpositive_disk_size(tmp_path: Path) -> None:
    """Reject resource values that cannot be used to create a Pod."""
    # GIVEN a profile with an invalid disk size
    (tmp_path / "runpod.yaml").write_text(
        "defaults: {}\nexperiments:\n  trial:\n    config: config.yaml\n    container_disk_gb: 0\n", encoding="utf-8"
    )

    # WHEN the profile is loaded
    # THEN the invalid resource setting becomes a submission input error
    with pytest.raises(SubmissionInputError):
        load_experiment(tmp_path, "trial")

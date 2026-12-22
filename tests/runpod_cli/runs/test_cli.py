"""Tests for the detached submit command."""

from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from runpod_cli import submission as common_submission
from runpod_cli.cli import app
from runpod_cli.options import SubmissionOptions
from runpod_cli.runs import cli as runs_cli


def test_submit_prepares_shared_options_and_dispatches_detached_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pass one packaged SubmissionOptions object to detached orchestration."""
    # GIVEN a valid project and Runpod configuration
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").touch()
    bootstrap = project / "runpod_bootstrap.sh"
    bootstrap.touch()
    api_environment = {
        "RUNPOD_API_KEY": "test-key",
        "RUNPOD_IMAGE": "image@sha256:" + "a" * 64,
        "RUNPOD_GPU_TYPE": "gpu-default",
    }
    storage = object()
    monkeypatch.setattr(
        runs_cli.R2Storage,
        "from_environment",
        classmethod(lambda _cls, _environment=None: storage),
    )

    def build_archive(_source: Path, destination: Path) -> Path:
        destination.touch()
        return destination

    monkeypatch.setattr(common_submission, "build_source_archive", build_archive)
    submitted: list[tuple[object, SubmissionOptions, str, int]] = []

    def submit_run(  # ruff: ignore[too-many-parameters] - mirrors submit_run's optional dataset input.
        supplied_storage: object,
        client: httpx.Client,
        options: SubmissionOptions,
        *,
        api_key: str,
        max_runtime_seconds: int,
        dataset: object | None = None,
    ) -> tuple[str, str]:
        del client, dataset
        submitted.append((supplied_storage, options, api_key, max_runtime_seconds))
        return "run-1", "pod-1"

    monkeypatch.setattr(runs_cli, "submit_run", submit_run)

    # WHEN a detached run is submitted with overrides
    result = CliRunner().invoke(
        app,
        [
            "submit",
            "--project-dir",
            str(project),
            "--gpu-type",
            "gpu-override",
            "--max-runtime-minutes",
            "7",
            "--container-disk-gb",
            "90",
        ],
        obj=api_environment,
    )

    # THEN the shared options and local credentials reach detached orchestration
    assert result.exit_code == 0
    supplied_storage, options, api_key, runtime_seconds = submitted[0]
    assert supplied_storage is storage
    assert options.project_dir == project
    assert options.bootstrap_script_path == bootstrap
    assert options.gpu_type_id == "gpu-override"
    assert options.container_disk_gb == 90  # ruff: ignore[magic-value-comparison] - explicit disk option under test.
    assert api_key == "test-key"
    assert runtime_seconds == 7 * 60
    assert "Submitted detached run run-1" in result.output


@pytest.mark.parametrize("config_flag", [True, False])
def test_submit_named_experiment_applies_profile_and_cli_disk_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, config_flag: bool
) -> None:
    """Resolve project profiles and apply the command-line disk override."""
    # GIVEN a project with an experiment config and a mocked Runpod boundary
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").touch()
    (project / "runpod_bootstrap.sh").touch()
    (project / "experiments").mkdir()
    experiment_config = project / "experiments" / "trial.yaml"
    experiment_config.write_text("steps: 3\n", encoding="utf-8")
    (project / "custom.yaml").write_text(
        "defaults:\n  image: image@sha256:" + "a" * 64 + "\n  gpu: gpu-profile\n"
        "experiments:\n  trial:\n    config: experiments/trial.yaml\n    container_disk_gb: 80\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(runs_cli.R2Storage, "from_environment", classmethod(lambda _cls, _env=None: object()))

    def build_archive(_source: Path, destination: Path) -> Path:
        destination.touch()
        return destination

    monkeypatch.setattr(common_submission, "build_source_archive", build_archive)
    submitted: list[tuple[SubmissionOptions, int]] = []

    def submit_run(
        _storage: object,
        _client: httpx.Client,
        options: SubmissionOptions,
        *,
        api_key: str,
        max_runtime_seconds: int,
        dataset: object | None = None,
    ) -> tuple[str, str]:
        del api_key, dataset
        submitted.append((options, max_runtime_seconds))
        return "run-1", "pod-1"

    monkeypatch.setattr(runs_cli, "submit_run", submit_run)

    # WHEN the profile is submitted with a disk override
    args = ["submit", "--project-dir", str(project), "--experiment", "trial", "--container-disk-gb", "91"]
    env = {"RUNPOD_API_KEY": "key", "RUNPOD_CONFIG": "custom.yaml"}
    if config_flag:
        args.extend(["--experiment-config", "custom.yaml"])
        env["RUNPOD_CONFIG"] = "missing.yaml"
    result = CliRunner().invoke(app, args, obj=env)

    # THEN profile settings and explicit disk size reach submission
    assert result.exit_code == 0
    options, runtime_seconds = submitted[0]
    assert options.gpu_type_id == "gpu-profile"
    assert options.container_disk_gb == 91  # ruff: ignore[magic-value-comparison] - explicit disk override under test.
    assert options.experiment_config_path == experiment_config
    assert runtime_seconds == 360 * 60

"""Tests for the detached submit command."""

from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from runpod_cli import submission as common_submission
from runpod_cli.cli import app
from runpod_cli.detached import cli as detached_cli
from runpod_cli.options import SubmissionOptions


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
        detached_cli.R2Storage,
        "from_environment",
        classmethod(lambda _cls, _environment=None: storage),
    )

    def build_archive(_source: Path, destination: Path) -> Path:
        destination.touch()
        return destination

    monkeypatch.setattr(common_submission, "build_source_archive", build_archive)
    submitted: list[tuple[object, SubmissionOptions, str, int]] = []

    def submit_detached(
        supplied_storage: object,
        client: httpx.Client,
        options: SubmissionOptions,
        *,
        api_key: str,
        max_runtime_seconds: int,
    ) -> tuple[str, str]:
        del client
        submitted.append((supplied_storage, options, api_key, max_runtime_seconds))
        return "run-1", "pod-1"

    monkeypatch.setattr(detached_cli, "submit_detached", submit_detached)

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
    assert api_key == "test-key"
    assert runtime_seconds == 7 * 60
    assert "Submitted detached run run-1" in result.output

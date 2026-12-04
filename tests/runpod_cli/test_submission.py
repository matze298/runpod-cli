"""Tests for the standalone Runpod CLI."""

from pathlib import Path

import pytest
from rich.text import Text
from typer.testing import CliRunner

from runpod_cli import submission
from runpod_cli.cli import app
from runpod_cli.runner import SubmissionOptions


def test_help_lists_target_project_and_image_options() -> None:
    """The CLI help exposes generic project and image selection."""
    # GIVEN the unified CLI
    # WHEN submission help is requested
    result = CliRunner().invoke(app, ["submit", "--help"], env={"COLUMNS": "160"})
    output = Text.from_ansi(result.output).plain

    # THEN project and image options are shown
    assert result.exit_code == 0  # ruff: ignore[assert] - pytest expectation.
    assert "--project-dir" in output  # ruff: ignore[assert] - pytest expectation.
    assert "--image" in output  # ruff: ignore[assert] - pytest expectation.
    assert "BadParameter" not in output  # ruff: ignore[assert] - help is user-facing.
    assert "Resources: Runpod console" in output  # ruff: ignore[assert] - help preserves setup pointer.


def test_missing_api_key_fails_before_building_the_wheel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject missing cloud credentials before local build or Pod creation."""
    # GIVEN the API key is absent and building is forbidden
    monkeypatch.setattr(submission, "build_wheel", lambda *_args: pytest.fail("wheel build should not run"))
    environment = {
        "RUNPOD_IMAGE": "ghcr.io/org/repo@sha256:" + "a" * 64,
        "RUNPOD_TEMPLATE_ID": "template-123",
        "RUNPOD_GPU_TYPE": "gpu-123",
    }

    # WHEN the submission command runs
    result = CliRunner().invoke(
        app, ["submit", "--project-dir", str(tmp_path), "--", "python", "-m", "example"], obj=environment
    )

    # THEN validation exits before building
    assert result.exit_code == 2  # ruff: ignore[assert, magic-value-comparison] - pytest expectation.


@pytest.mark.parametrize(
    ("missing_key", "message"),
    [
        ("RUNPOD_IMAGE", "digest-pinned base image"),
        ("RUNPOD_TEMPLATE_ID", "RUNPOD_TEMPLATE_ID"),
        ("RUNPOD_GPU_TYPE", "RUNPOD_GPU_TYPE"),
    ],
)
def test_missing_runpod_settings_fail_before_building_wheel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    missing_key: str,
    message: str,
) -> None:
    """Reject incomplete Runpod configuration before local build or Pod creation."""
    # GIVEN one required Runpod setting is absent and building is forbidden
    monkeypatch.setattr(submission, "build_wheel", lambda *_args: pytest.fail("wheel build should not run"))
    environment = {
        "RUNPOD_API_KEY": "test-key",
        "RUNPOD_IMAGE": "ghcr.io/org/repo@sha256:" + "a" * 64,
        "RUNPOD_TEMPLATE_ID": "template-123",
        "RUNPOD_GPU_TYPE": "gpu-123",
        "RUNPOD_GPU_COUNT": "1",
        "RUNPOD_VOLUME_IN_GB": "10",
    }
    environment.pop(missing_key)

    # WHEN the submission command runs
    result = CliRunner().invoke(app, ["submit", "--project-dir", str(tmp_path), "--", "python"], obj=environment)

    # THEN validation reports the setting before building
    assert result.exit_code == 2  # ruff: ignore[assert, magic-value-comparison] - pytest expectation.
    assert message in Text.from_ansi(result.output).plain  # ruff: ignore[assert] - pytest expectation.


def test_missing_project_metadata_fails_before_building_the_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject non-project directories before invoking uv or contacting Runpod."""
    # GIVEN the selected directory has no project metadata and building is forbidden
    monkeypatch.setattr(submission, "build_wheel", lambda *_args: pytest.fail("wheel build should not run"))
    environment = {
        "RUNPOD_API_KEY": "test-key",
        "RUNPOD_IMAGE": "ghcr.io/org/repo@sha256:" + "a" * 64,
        "RUNPOD_TEMPLATE_ID": "template-123",
        "RUNPOD_GPU_TYPE": "gpu-123",
        "RUNPOD_GPU_COUNT": "1",
        "RUNPOD_VOLUME_IN_GB": "10",
    }

    # WHEN the submission command runs
    result = CliRunner().invoke(app, ["submit", "--project-dir", str(tmp_path), "--", "python"], obj=environment)

    # THEN validation exits before attempting a wheel build
    assert result.exit_code == 2  # ruff: ignore[assert, magic-value-comparison] - pytest expectation.


def test_builds_selected_project_and_preserves_remote_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Build the selected project wheel and pass the command to submit."""
    # GIVEN a valid local project and Runpod configuration
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    (project_dir / "pyproject.toml").write_text("[project]\nname='demo'\nversion='0.1.0'\n")
    environment = {
        "RUNPOD_API_KEY": "test-key",
        "RUNPOD_IMAGE": "ghcr.io/org/repo@sha256:" + "a" * 64,
        "RUNPOD_TEMPLATE_ID": "template-123",
        "RUNPOD_GPU_TYPE": "gpu-123",
        "RUNPOD_GPU_COUNT": "1",
        "RUNPOD_VOLUME_IN_GB": "10",
    }
    built: list[tuple[Path, Path]] = []
    submitted: list[SubmissionOptions] = []

    def fake_build(source: Path, output: Path) -> Path:
        output.mkdir(parents=True, exist_ok=True)
        wheel = output / "demo.whl"
        wheel.touch()
        built.append((source, output))
        return wheel

    def fake_submit(options: SubmissionOptions, *, manager: object, transport: object) -> int:
        del manager, transport
        submitted.append(options)
        return 0

    monkeypatch.setattr(submission, "build_wheel", fake_build)
    monkeypatch.setattr(submission, "RunpodSDKManager", lambda _api_key: object())
    transport_settings: list[dict[str, object]] = []

    def fake_transport(**kwargs: object) -> object:
        transport_settings.append(kwargs)
        return object()

    monkeypatch.setattr(submission, "RunpodSSHTransport", fake_transport)
    monkeypatch.setattr(submission, "submit", fake_submit)

    # WHEN a command is submitted with a GPU override
    result = CliRunner().invoke(
        app,
        [
            "submit",
            "--project-dir",
            str(project_dir),
            "--gpu-type",
            "gpu-override",
            "--gpu-count",
            "2",
            "--volume-in-gb",
            "40",
            "--remote-workdir",
            "/custom/work",
            "--remote-python",
            "/opt/venv/bin/python",
            "--remote-uv",
            "/opt/bin/uv",
            "--remote-staging-dir",
            "/scratch/staging",
            "--",
            "python",
            "-m",
            "demo.train",
            "--epochs",
            "2",
        ],
        obj=environment,
    )

    # THEN the selected project and command reach the runner
    assert result.exit_code == 0  # ruff: ignore[assert] - pytest expectation.
    assert built[0][0] == project_dir  # ruff: ignore[assert] - pytest expectation.
    options = submitted[0]
    assert options.command == ("python", "-m", "demo.train", "--epochs", "2")  # ruff: ignore[assert] - pytest expectation.
    assert options.gpu_type_id == "gpu-override"  # ruff: ignore[assert] - pytest expectation.
    assert options.cpu_type_id is None  # ruff: ignore[assert] - GPU option overrides CPU env selection.
    assert options.gpu_count == 2  # ruff: ignore[assert, magic-value-comparison] - explicit CLI override.
    assert options.volume_in_gb == 40  # ruff: ignore[assert, magic-value-comparison] - explicit CLI override.
    assert options.remote_staging_dir.as_posix() == "/scratch/staging"  # ruff: ignore[assert] - pytest expectation.
    assert str(transport_settings[0]["workdir"]) == "/custom/work"  # ruff: ignore[assert] - pytest expectation.
    assert transport_settings[0]["python"] == "/opt/venv/bin/python"  # ruff: ignore[assert] - pytest expectation.
    assert transport_settings[0]["uv"] == "/opt/bin/uv"  # ruff: ignore[assert] - pytest expectation.


def test_cpu_submission_overrides_gpu_environment_and_uses_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Select a CPU Pod from CLI while ignoring GPU settings from the environment."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    (project_dir / "pyproject.toml").write_text("[project]\nname='demo'\nversion='0.1.0'\n")
    environment = {
        "RUNPOD_API_KEY": "test-key",
        "RUNPOD_IMAGE": "ghcr.io/org/repo@sha256:" + "a" * 64,
        "RUNPOD_TEMPLATE_ID": "template-123",
        "RUNPOD_GPU_TYPE": "gpu-from-env",
        "RUNPOD_GPU_COUNT": "3",
    }
    monkeypatch.setattr(submission, "build_wheel", lambda _source, _output: project_dir / "demo.whl")
    submitted: list[SubmissionOptions] = []

    def fake_submit(options: SubmissionOptions, *, manager: object, transport: object) -> int:
        del manager, transport
        submitted.append(options)
        return 0

    monkeypatch.setattr(submission, "RunpodSDKManager", lambda _api_key: object())
    monkeypatch.setattr(submission, "RunpodSSHTransport", lambda **_kwargs: object())
    monkeypatch.setattr(submission, "submit", fake_submit)

    result = CliRunner().invoke(
        app,
        ["submit", "--project-dir", str(project_dir), "--cpu-type", "cpu3g-4-16", "--", "python", "train.py"],
        obj=environment,
    )

    assert result.exit_code == 0  # ruff: ignore[assert] - pytest expectation.
    assert submitted[0].gpu_type_id is None  # ruff: ignore[assert] - CPU CLI option overrides GPU env.
    assert submitted[0].cpu_type_id == "cpu3g-4-16"  # ruff: ignore[assert] - pytest expectation.
    assert submitted[0].gpu_count == 1  # ruff: ignore[assert] - CPU default.
    assert submitted[0].volume_in_gb == 0  # ruff: ignore[assert] - no implicit volume.


def test_cpu_persistent_volume_is_rejected_before_wheel_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject CPU persistent-volume requests before starting the local build."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    (project_dir / "pyproject.toml").touch()
    monkeypatch.setattr(submission, "build_wheel", lambda *_args: pytest.fail("wheel build should not run"))
    environment = {
        "RUNPOD_API_KEY": "test-key",
        "RUNPOD_IMAGE": "ghcr.io/org/repo@sha256:" + "a" * 64,
        "RUNPOD_TEMPLATE_ID": "template-123",
        "RUNPOD_GPU_TYPE": "gpu-from-env",
    }

    result = CliRunner().invoke(
        app,
        [
            "submit",
            "--project-dir",
            str(project_dir),
            "--cpu-type",
            "cpu3g-4-16",
            "--volume-in-gb",
            "10",
            "--",
            "python",
        ],
        obj=environment,
    )

    assert result.exit_code == 2  # ruff: ignore[assert, magic-value-comparison] - invalid CPU storage request.


@pytest.mark.parametrize(
    ("selector_args", "environment", "message"),
    [
        ([], {"RUNPOD_GPU_TYPE": "", "RUNPOD_CPU_TYPE_ID": ""}, "exactly one"),
        (["--gpu-type", "gpu-1", "--cpu-type", "cpu-1"], {}, "exactly one"),
        (["--gpu-type", "gpu-1", "--gpu-count", "0"], {}, "GPU count"),
    ],
)
def test_invalid_resource_settings_fail_before_building_wheel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    selector_args: list[str],
    environment: dict[str, str],
    message: str,
) -> None:
    """Reject absent, conflicting, or invalid resource settings before wheel building."""
    monkeypatch.setattr(submission, "build_wheel", lambda *_args: pytest.fail("wheel build should not run"))
    configured_environment = {
        "RUNPOD_API_KEY": "test-key",
        "RUNPOD_IMAGE": "ghcr.io/org/repo@sha256:" + "a" * 64,
        "RUNPOD_TEMPLATE_ID": "template-123",
        "RUNPOD_GPU_TYPE": "gpu-1",
        "RUNPOD_CPU_TYPE_ID": "",
        **environment,
    }
    (tmp_path / "pyproject.toml").touch()

    result = CliRunner().invoke(
        app,
        ["submit", "--project-dir", str(tmp_path), *selector_args, "--", "python"],
        obj=configured_environment,
        env={"COLUMNS": "160"},
    )

    assert result.exit_code == 2  # ruff: ignore[assert, magic-value-comparison] - CLI validation failure.
    assert message.casefold() in Text.from_ansi(result.output).plain.casefold()  # ruff: ignore[assert] - diagnostic is visible.

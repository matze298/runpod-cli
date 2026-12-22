"""Tests for the unified Runpod command surface."""

import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from runpod_cli import cli as cli_module
from runpod_cli.cli import app, configure
from runpod_cli.errors import SubmissionRuntimeError


@pytest.mark.parametrize("command", ["get-gpus", "get-cpus", "get-pods", "doctor", "submit", "runs"])
def test_commands_are_exposed(command: str) -> None:
    """Each resource and submission command has standalone help."""
    # GIVEN the unified CLI
    # WHEN requesting command help
    result = CliRunner().invoke(app, [command, "--help"])

    # THEN help succeeds without contacting Runpod
    assert result.exit_code == 0


def test_runs_watch_help_is_available() -> None:
    """A detached run can be watched later by ID."""
    result = CliRunner().invoke(app, ["runs", "watch", "--help"])

    assert result.exit_code == 0
    assert "run_id" in result.output


def test_configure_loads_default_dotenv_files_with_shell_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Load both local dotenv defaults while preserving shell and runpod-specific values."""
    # GIVEN a general dotenv file, a Runpod-specific file, and one shell override
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RUNPOD_DEFAULT_TEST", raising=False)
    monkeypatch.delenv("RUNPOD_SPECIFIC_TEST", raising=False)
    monkeypatch.setenv("RUNPOD_SHELL_TEST", "shell")
    (tmp_path / ".env").write_text(
        "RUNPOD_DEFAULT_TEST=general\nRUNPOD_SPECIFIC_TEST=general\nRUNPOD_SHELL_TEST=dotenv\n",
        encoding="utf-8",
    )
    (tmp_path / ".env.runpod").write_text("RUNPOD_SPECIFIC_TEST=runpod\n", encoding="utf-8")

    # WHEN default dotenv discovery runs
    configure()

    # THEN .env.runpod wins over .env, while the shell remains authoritative
    assert os.environ["RUNPOD_DEFAULT_TEST"] == "general"
    assert os.environ["RUNPOD_SPECIFIC_TEST"] == "runpod"
    assert os.environ["RUNPOD_SHELL_TEST"] == "shell"


def test_main_preserves_submission_error_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let runtime errors escape the CLI entrypoint without custom rewriting."""
    # GIVEN an application that raises a submission error
    error_message = "specific Runpod API failure"

    def fail() -> None:
        raise SubmissionRuntimeError(error_message)

    monkeypatch.setattr(cli_module, "app", fail)

    # WHEN the CLI entrypoint runs
    with pytest.raises(SubmissionRuntimeError, match=error_message):
        cli_module.main()

    # THEN the original exception escapes without conversion to a Typer exit


def test_doctor_accepts_experiment_config_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pass the selected experiment config file to diagnostics."""
    # GIVEN a mocked diagnostic boundary
    selected: list[Path | None] = []

    def check_configuration(
        _project_dir: Path,
        _env: object,
        _client: object,
        *,
        experiment: str | None,
        experiment_config_path: Path | None,
    ) -> dict[str, str | None]:
        assert experiment == "trial"
        selected.append(experiment_config_path)
        return {"Experiment": None}

    monkeypatch.setattr(cli_module, "check_configuration", check_configuration)

    # WHEN an explicit experiment config file is passed to doctor
    result = CliRunner().invoke(
        app,
        [
            "doctor",
            "--project-dir",
            str(tmp_path),
            "--experiment",
            "trial",
            "--experiment-config",
            "configs/custom.yaml",
        ],
    )

    # THEN the diagnostic receives the selected path
    assert result.exit_code == 0
    assert selected == [Path("configs/custom.yaml")]

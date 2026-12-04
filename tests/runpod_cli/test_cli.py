"""Tests for the unified Runpod command surface."""

import pytest
from typer.testing import CliRunner

from runpod_cli import cli
from runpod_cli.cli import app
from runpod_cli.errors import SubmissionRuntimeError


@pytest.mark.parametrize("command", ["get-gpus", "get-cpus", "get-pods", "doctor", "submit", "terminate"])
def test_commands_are_exposed(command: str) -> None:
    """Each resource and submission command has standalone help."""
    # GIVEN the unified CLI
    # WHEN requesting command help
    result = CliRunner().invoke(app, [command, "--help"])

    # THEN help succeeds without contacting Runpod
    assert result.exit_code == 0  # ruff: ignore[assert] - pytest expectation.


def test_terminate_deletes_selected_pod(monkeypatch: pytest.MonkeyPatch) -> None:
    """Terminate a Pod using the API key from the existing Runpod environment."""
    terminated: list[str] = []

    class Manager:
        def __init__(self, api_key: str) -> None:
            assert api_key == "test-key"  # ruff: ignore[assert] - verifies manager configuration.

        @staticmethod
        def terminate(pod_id: str) -> None:
            terminated.append(pod_id)

    monkeypatch.setattr(cli, "RunpodSDKManager", Manager)
    result = CliRunner().invoke(app, ["terminate", "pod-123"], env={"RUNPOD_API_KEY": "test-key"})

    assert result.exit_code == 0  # ruff: ignore[assert] - pytest expectation.
    assert terminated == ["pod-123"]  # ruff: ignore[assert] - selected Pod was terminated.
    assert "pod-123" in result.output  # ruff: ignore[assert] - user sees success.


def test_terminate_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject missing credentials before attempting termination."""
    monkeypatch.delenv("RUNPOD_API_KEY", raising=False)
    monkeypatch.delenv("RUNPOD_ENV_FILE", raising=False)

    class Manager:
        def __init__(self, _api_key: str) -> None:
            pytest.fail("SDK manager should not be constructed")

    monkeypatch.setattr(cli, "RunpodSDKManager", Manager)
    result = CliRunner().invoke(app, ["terminate", "pod-123"], env={})

    assert result.exit_code == 2  # ruff: ignore[assert, magic-value-comparison] - CLI validation failure.
    assert "RUNPOD_API_KEY" in result.output  # ruff: ignore[assert] - actionable setting name.


def test_terminate_reports_sdk_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn an SDK lifecycle error into a concise CLI error."""

    class Manager:
        def __init__(self, _api_key: str) -> None:
            pass

        @staticmethod
        def terminate(_pod_id: str) -> None:
            message = "Runpod request failed"
            raise SubmissionRuntimeError(message)

    monkeypatch.setattr(cli, "RunpodSDKManager", Manager)
    result = CliRunner().invoke(app, ["terminate", "pod-123"], env={"RUNPOD_API_KEY": "test-key"})

    assert result.exit_code == 1  # ruff: ignore[assert] - remote failure.
    assert "Runpod request failed" in result.output  # ruff: ignore[assert] - error is actionable.

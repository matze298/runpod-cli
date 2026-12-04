"""Tests for the unified Runpod command surface."""

import pytest
from typer.testing import CliRunner

from runpod_cli.cli import app


@pytest.mark.parametrize("command", ["get-gpus", "get-cpus", "get-pods", "doctor", "submit"])
def test_commands_are_exposed(command: str) -> None:
    """Each resource and submission command has standalone help."""
    # GIVEN the unified CLI
    # WHEN requesting command help
    result = CliRunner().invoke(app, [command, "--help"])

    # THEN help succeeds without contacting Runpod
    assert result.exit_code == 0  # ruff: ignore[assert] - pytest expectation.

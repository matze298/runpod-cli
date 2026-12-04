"""Tests for local wheel building."""

from pathlib import Path

import pytest

from runpod_cli.errors import SubmissionError
from runpod_cli.wheel import build_wheel


def test_build_wheel_rejects_directory_without_project_metadata(tmp_path: Path) -> None:
    """Fail locally when the target directory is not a Python project."""
    # GIVEN a directory without pyproject.toml
    # WHEN a wheel build is requested
    with pytest.raises(SubmissionError) as error:
        build_wheel(tmp_path, tmp_path / "wheels")

    # THEN a submission error identifies the missing metadata
    assert "pyproject.toml" in str(error.value)  # ruff: ignore[assert] - pytest expectation.

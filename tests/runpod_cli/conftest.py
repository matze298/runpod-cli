"""Shared fixtures for Runpod CLI tests."""

from pathlib import Path, PurePosixPath

import pytest

from runpod_cli.runner import SubmissionOptions


@pytest.fixture
def submission_options(tmp_path: Path) -> SubmissionOptions:
    """Provide valid options and a local placeholder wheel for adapter tests.

    Returns:
        Valid submission options with a temporary wheel artifact.
    """
    wheel_path = tmp_path / "dist" / "project.whl"
    wheel_path.parent.mkdir(parents=True, exist_ok=True)
    wheel_path.touch()
    return SubmissionOptions(
        project_dir=tmp_path,
        wheel_path=wheel_path,
        image_ref="ghcr.io/org/repo-runpod-base@sha256:" + "a" * 64,
        template_id="template-123",
        gpu_type_id="NVIDIA GeForce RTX 4090",
        command=("python", "-m", "example"),
        output_dir=tmp_path / "outputs",
        remote_output_dir=PurePosixPath("/runpod-outputs"),
        container_disk_gb=50,
        startup_timeout_seconds=1,
        poll_interval_seconds=0,
    )

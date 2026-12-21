"""Tests for shared Runpod configuration validation."""

import pytest

from runpod_cli.errors import SubmissionInputError
from runpod_cli.runpod.auth import resolve_api_key
from runpod_cli.runpod.config import resolve_submission_values, validate_container_disk


def test_resolves_credentials_and_compute_overrides() -> None:
    """Trim environment values and prefer explicit CLI overrides."""
    # GIVEN shell defaults and explicit values
    environment = {
        "RUNPOD_API_KEY": " env-key ",
        "RUNPOD_IMAGE": "env-image@sha256:" + "a" * 64,
        "RUNPOD_GPU_TYPE": "env-gpu",
    }

    # WHEN shared settings are resolved
    api_key = resolve_api_key(environment)
    image, gpu = resolve_submission_values(environment, image=" cli-image@sha256:" + "b" * 64, gpu_type=" cli-gpu ")

    # THEN credentials are normalized and explicit compute values win
    assert api_key == "env-key"
    assert image == "cli-image@sha256:" + "b" * 64
    assert gpu == "cli-gpu"


@pytest.mark.parametrize(
    ("image", "gpu", "message"),
    [
        ("", "gpu", "RUNPOD_IMAGE"),
        ("image:latest", "gpu", "digest"),
        ("image@sha256:" + "a" * 64, " ", "GPU"),
    ],
)
def test_rejects_invalid_compute_values(image: str, gpu: str, message: str) -> None:
    """Reject invalid images and GPU selections before a Pod request."""
    # GIVEN required values with one invalid field
    environment = {"RUNPOD_IMAGE": image, "RUNPOD_GPU_TYPE": gpu}

    # WHEN compute settings are resolved
    with pytest.raises(SubmissionInputError, match=message):
        resolve_submission_values(environment)

    # THEN no remote operation is needed to validate them


def test_rejects_nonpositive_container_disk() -> None:
    """Require a positive container disk size."""
    # GIVEN a zero-sized disk
    # WHEN Pod configuration is validated
    with pytest.raises(SubmissionInputError, match="positive"):
        validate_container_disk(0)

    # THEN validation stops before Pod creation

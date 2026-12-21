"""Resolve shared Runpod credentials and Pod submission settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

from runpod_cli.errors import SubmissionInputError
from runpod_cli.images import is_digest_pinned

if TYPE_CHECKING:
    from collections.abc import Mapping


def resolve_submission_values(
    environment: Mapping[str, str],
    *,
    image: str | None = None,
    gpu_type: str | None = None,
) -> tuple[str, str]:
    """Resolve and validate common image and GPU values.

    Returns:
        The validated image reference and GPU ID.

    Raises:
        SubmissionInputError: The image or GPU setting is invalid.
    """
    image_ref = (image or environment.get("RUNPOD_IMAGE", "")).strip()
    gpu_type_id = (gpu_type or environment.get("RUNPOD_GPU_TYPE", "")).strip()
    if not image_ref:
        message = "Set --image or RUNPOD_IMAGE to a digest-pinned base image."
        raise SubmissionInputError(message)
    if not gpu_type_id:
        message = "Set RUNPOD_GPU_TYPE or pass --gpu-type."
        raise SubmissionInputError(message)
    validate_compute(image_ref, gpu_type_id)
    return image_ref, gpu_type_id


def validate_compute(image_ref: str, gpu_type_id: str) -> None:
    """Validate the immutable image and GPU values used to create a Pod.

    Raises:
        SubmissionInputError: The image is mutable or the GPU ID is blank.
    """
    if not is_digest_pinned(image_ref):
        message = "Runpod image must be pinned by an @sha256: digest."
        raise SubmissionInputError(message)
    if not gpu_type_id.strip():
        message = "A Runpod GPU type ID is required."
        raise SubmissionInputError(message)


def validate_container_disk(disk_gb: int) -> None:
    """Validate the container disk size shared by both Pod modes.

    Raises:
        SubmissionInputError: The requested disk size is not positive.
    """
    if disk_gb < 1:
        message = "Container disk size must be positive."
        raise SubmissionInputError(message)

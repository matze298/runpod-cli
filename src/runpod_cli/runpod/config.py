"""Resolve shared Runpod credentials and Pod submission settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from runpod_cli.errors import SubmissionInputError
from runpod_cli.images import is_digest_pinned
from runpod_cli.runpod.auth import resolve_api_key

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class RunpodSubmissionConfig:
    """Required Runpod settings shared by attached and detached submissions."""

    api_key: str
    image_ref: str
    gpu_type_id: str


def resolve_submission_config(
    environment: Mapping[str, str],
    *,
    image: str | None = None,
    gpu_type: str | None = None,
) -> RunpodSubmissionConfig:
    """Resolve and validate common Runpod environment and CLI values.

    Returns:
        The validated Runpod API key, image reference, and GPU ID.

    Raises:
        SubmissionInputError: A credential, image, or GPU setting is invalid.
    """
    api_key = resolve_api_key(environment)
    image_ref = (image or environment.get("RUNPOD_IMAGE", "")).strip()
    gpu_type_id = (gpu_type or environment.get("RUNPOD_GPU_TYPE", "")).strip()
    if not image_ref:
        message = "Set --image or RUNPOD_IMAGE to a digest-pinned base image."
        raise SubmissionInputError(message)
    if not gpu_type_id:
        message = "Set RUNPOD_GPU_TYPE or pass --gpu-type."
        raise SubmissionInputError(message)
    validate_compute(image_ref, gpu_type_id)
    return RunpodSubmissionConfig(api_key, image_ref, gpu_type_id)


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

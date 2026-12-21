"""Runpod SDK lifecycle adapter."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, cast

import runpod

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError

if TYPE_CHECKING:
    from runpod_cli.options import SubmissionOptions


class RunpodSDKManager:
    """Pod lifecycle adapter backed by the official Runpod Python SDK."""

    def __init__(self, api_key: str) -> None:
        """Configure the SDK with the user's API key.

        Raises:
            SubmissionError: If the API key is missing.
        """
        if not api_key:
            message = "Set RUNPOD_API_KEY before submitting a Pod."
            raise SubmissionError(message)
        runpod.api_key = api_key

    @staticmethod
    def create(options: SubmissionOptions) -> str:
        """Create a GPU Pod and ask Runpod to inject the account SSH key.

        Returns:
            The newly created Pod ID.

        Raises:
            SubmissionRuntimeError: If the SDK does not return a Pod ID.
        """
        pod = runpod.create_pod(
            name=f"runpod-cli-{uuid.uuid4().hex[:8]}",
            image_name=options.image_ref,
            gpu_type_id=options.gpu_type_id,
            template_id=options.template_id,
            container_disk_in_gb=options.container_disk_gb,
            ports="22/tcp",
            start_ssh=True,
        )
        pod_id = pod.get("id")
        if not pod_id:
            message = "Runpod created a Pod without returning its ID."
            raise SubmissionRuntimeError(message)
        return str(pod_id)

    @staticmethod
    def get_pod(pod_id: str) -> dict[str, object] | None:
        """Return state from the Runpod Pod API."""
        pod = runpod.get_pod(pod_id)
        return cast("dict[str, object] | None", pod)

    @staticmethod
    def stop(pod_id: str) -> None:
        """Stop the Pod through the Runpod SDK, retaining it for inspection."""
        runpod.stop_pod(pod_id)

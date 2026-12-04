"""Runpod SDK lifecycle adapter."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, cast

import runpod

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError

if TYPE_CHECKING:
    from runpod_cli.runner import SubmissionOptions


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
        self._api_key = api_key
        runpod.api_key = api_key

    def create(self, options: SubmissionOptions) -> str:
        """Create a CPU or GPU Pod with the selected template and SSH key.

        Returns:
            The newly created Pod ID.

        Raises:
            SubmissionError: If the account has no SSH public key.
            SubmissionRuntimeError: If the SDK does not return a Pod ID.
        """
        user = runpod.get_user(api_key=self._api_key)
        public_key = user.get("pubKey")
        if not public_key:
            message = (
                "Add an SSH public key to your Runpod account before submitting; "
                "the key is installed in the Pod for secure file transfer."
            )
            raise SubmissionError(message)
        if options.gpu_type_id:
            pod = runpod.create_pod(
                name=f"runpod-cli-{uuid.uuid4().hex[:8]}",
                image_name=options.image_ref,
                gpu_type_id=options.gpu_type_id,
                gpu_count=options.gpu_count,
                template_id=options.template_id,
                container_disk_in_gb=options.container_disk_gb,
                volume_in_gb=options.volume_in_gb,
                ports="22/tcp",
                start_ssh=True,
                env={"PUBLIC_KEY": str(public_key)},
            )
        else:
            pod = runpod.create_pod(
                name=f"runpod-cli-{uuid.uuid4().hex[:8]}",
                image_name=options.image_ref,
                instance_id=options.cpu_type_id,
                template_id=options.template_id,
                container_disk_in_gb=options.container_disk_gb,
                volume_in_gb=options.volume_in_gb,
                ports="22/tcp",
                start_ssh=True,
                env={"PUBLIC_KEY": str(public_key)},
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
    def terminate(pod_id: str) -> None:
        """Delete the Pod through the Runpod SDK."""
        runpod.terminate_pod(pod_id)

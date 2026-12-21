"""Runpod v2 Pod creation and detached run submission service.

Detached runs need the v2 lifecycle fields (`terminateOnExit` and `stopAt`) that
the attached SSH submission does not use, so Pod creation stays on this API path.
Shared source, image, GPU, and disk inputs come from ProjectSubmissionOptions.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import httpx

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError
from runpod_cli.pod_launcher import build_pod_command
from runpod_cli.read_api import RunpodReadAPI
from runpod_cli.run_archive import package_inputs

if TYPE_CHECKING:
    from runpod_cli.options import ProjectSubmissionOptions
    from runpod_cli.storage import RunStorage


UPLOAD_GRACE_SECONDS = 1800
MAX_PRESIGN_SECONDS = 604800
MAX_SINGLE_UPLOAD_BYTES = 5 * 1024**3 - 5 * 1024**2


@dataclass(frozen=True, slots=True)
class DetachedPodRequest:
    """Fields required to create a detached Pod."""

    api_key: str
    name: str
    image: str
    gpu_type: str
    disk_gb: int
    args: str
    stop_at: datetime


def create_detached_pod(client: httpx.Client, options: DetachedPodRequest) -> str:
    """Create a Pod with native exit and deadline lifecycle controls.

    Returns:
        The created or reconciled Pod ID.

    Raises:
        SubmissionRuntimeError: Runpod rejected the request or the Pod ID is ambiguous.
    """
    body = {
        "name": options.name,
        "image": options.image,
        "gpu": {"id": options.gpu_type, "count": 1},
        "disk": options.disk_gb,
        "args": options.args,
        "startSsh": False,
        "restarts": {"policy": "NEVER", "terminateOnExit": True},
        "stopAt": options.stop_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    }
    try:
        response = client.post(
            "https://api.runpod.io/v2/pods",
            headers={"Authorization": f"Bearer {options.api_key}"},
            json=body,
        )
        response.raise_for_status()
        payload: object = response.json()
    except (httpx.HTTPError, ValueError) as error:
        try:
            matches = [
                record
                for record in RunpodReadAPI(client, options.api_key).list_pods()
                if record.get("name") == options.name
            ]
        except SubmissionRuntimeError:
            matches = []
        if len(matches) == 1:
            return str(matches[0]["id"])
        message = f"Could not confirm detached Pod {options.name}; inspect Runpod by this exact name before retrying."
        raise SubmissionRuntimeError(message) from error
    if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
        message = f"Runpod created Pod {options.name} without returning its ID; inspect Runpod before retrying."
        raise SubmissionRuntimeError(message)
    return str(payload["id"])


def submit_detached(
    storage: RunStorage,
    api_client: httpx.Client,
    options: ProjectSubmissionOptions,
    *,
    api_key: str,
    max_runtime_seconds: int,
) -> tuple[str, str]:
    """Upload a run bundle and create its bounded Pod.

    Returns:
        The new UUID run ID and the bound Runpod Pod ID.

    Raises:
        SubmissionError: Runtime exceeds the presigned URL limit.
    """
    if max_runtime_seconds <= 0 or max_runtime_seconds + UPLOAD_GRACE_SECONDS > MAX_PRESIGN_SECONDS:
        message = "--max-runtime must be positive and no longer than 6 days 23 hours."
        raise SubmissionError(message)
    run_id = str(uuid.uuid4())
    prefix = storage.run_prefix(run_id)
    input_key = f"{prefix}input.tar.gz"
    result_key = f"{prefix}result.tar.gz"
    lifetime = max_runtime_seconds + UPLOAD_GRACE_SECONDS
    record = {
        "run_id": run_id,
        "pod_id": None,
        "pod_name": f"runpod-cli-{run_id}",
        "created_at": datetime.now(UTC).isoformat(),
        "max_runtime_seconds": max_runtime_seconds,
        "image": options.image_ref,
        "gpu_type": options.gpu_type_id,
    }
    input_bundle = package_inputs(options.source_archive_path, options.bootstrap_script_path)
    if len(input_bundle) > MAX_SINGLE_UPLOAD_BYTES:
        message = "Input bundle exceeds R2's 4.995 GiB single-upload limit."
        raise SubmissionError(message)
    storage.put(f"{prefix}request.json", json.dumps(record, sort_keys=True).encode(), content_type="application/json")
    storage.put(input_key, input_bundle, content_type="application/gzip")
    input_url = storage.presign(input_key, operation="get_object", expires_seconds=lifetime)
    result_url = storage.presign(result_key, operation="put_object", expires_seconds=lifetime)
    config = {
        "run_id": run_id,
        "input_url": input_url,
        "result_url": result_url,
        "max_runtime_seconds": max_runtime_seconds,
    }
    pod_name = f"runpod-cli-{run_id}"
    now = datetime.now(UTC)
    pod_id = create_detached_pod(
        api_client,
        DetachedPodRequest(
            api_key=api_key,
            name=pod_name,
            image=options.image_ref,
            gpu_type=options.gpu_type_id,
            disk_gb=options.container_disk_gb,
            args=build_pod_command(config),
            stop_at=now + timedelta(seconds=lifetime),
        ),
    )
    record["pod_id"] = pod_id
    record["created_at"] = now.isoformat()
    storage.put(f"{prefix}request.json", json.dumps(record, sort_keys=True).encode(), content_type="application/json")
    return run_id, pod_id

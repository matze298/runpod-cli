"""Runpod Pod creation operations using the v2 API."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from runpod_cli.errors import SubmissionRuntimeError
from runpod_cli.runpod.auth import bearer_headers
from runpod_cli.runpod.read_api import RunpodReadAPI


# ruff: ignore[too-many-parameters] - map the documented Runpod create-Pod fields directly.
def create_detached_pod(
    client: httpx.Client,
    *,
    api_key: str,
    name: str,
    image: str,
    gpu_type: str,
    disk_gb: int,
    args: str,
    stop_at: datetime,
) -> str:
    """Create a Pod with native exit and deadline lifecycle controls.

    Returns:
        The created or reconciled Pod ID.

    Raises:
        SubmissionRuntimeError: Runpod rejected the request or the Pod ID is ambiguous.
    """
    body = {
        "name": name,
        "image": image,
        "gpu": {"id": gpu_type, "count": 1},
        "disk": disk_gb,
        "args": args,
        "startSsh": False,
        "restarts": {"policy": "NEVER", "terminateOnExit": True},
        "stopAt": stop_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    }
    try:
        response = client.post(
            "https://api.runpod.io/v2/pods",
            headers=bearer_headers(api_key),
            json=body,
        )
        response.raise_for_status()
        payload: object = response.json()
    except (httpx.HTTPError, ValueError) as error:
        try:
            matches = [record for record in RunpodReadAPI(client, api_key).list_pods() if record.get("name") == name]
        except SubmissionRuntimeError:
            matches = []
        if len(matches) == 1:
            return str(matches[0]["id"])
        message = f"Could not confirm detached Pod {name}; inspect Runpod by this exact name before retrying."
        raise SubmissionRuntimeError(message) from error
    if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
        message = f"Runpod created Pod {name} without returning its ID; inspect Runpod before retrying."
        raise SubmissionRuntimeError(message)
    return str(payload["id"])

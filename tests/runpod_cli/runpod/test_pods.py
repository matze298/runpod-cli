"""Tests for Runpod Pod creation operations."""

import json
from datetime import UTC, datetime

import httpx

from runpod_cli.runpod.pods import create_detached_pod


def test_detached_pod_uses_native_lifecycle_controls() -> None:
    """Create a one-shot Pod with a hard stop deadline."""
    # GIVEN a Runpod create API fixture
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"id": "pod-1"})

    # WHEN a detached Pod is created
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        pod_id = create_detached_pod(
            client,
            api_key="key",
            name="runpod-cli-run",
            image="image@sha256:" + "a" * 64,
            gpu_type="gpu",
            disk_gb=50,
            args="python -c pass",
            stop_at=datetime(2030, 1, 1, tzinfo=UTC),
        )

    # THEN Runpod owns Pod shutdown when the entrypoint exits or reaches stopAt
    body = json.loads(requests[0].content)
    assert pod_id == "pod-1"
    assert requests[0].headers["Authorization"] == "Bearer key"
    assert body["restarts"] == {"policy": "NEVER", "terminateOnExit": True}
    assert body["stopAt"] == "2030-01-01T00:00:00Z"


def test_ambiguous_pod_create_reconciles_by_unique_name() -> None:
    """Look up an ambiguously created Pod instead of risking a duplicate."""
    # GIVEN a create request whose response is lost after the Pod is created
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.method == "POST":
            message = "connection dropped after create"
            raise httpx.ConnectError(message, request=request)
        return httpx.Response(
            200,
            json={"pods": [{"id": "pod-1", "name": "runpod-cli-run"}], "pagination": {"hasNextPage": False}},
        )

    # WHEN submission reconciles by the unique generated name
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        pod_id = create_detached_pod(
            client,
            api_key="key",
            name="runpod-cli-run",
            image="image@sha256:" + "a" * 64,
            gpu_type="gpu",
            disk_gb=50,
            args="python -c pass",
            stop_at=datetime(2030, 1, 1, tzinfo=UTC),
        )

    # THEN exactly one Pod is identified, with no second create request
    assert pod_id == "pod-1"
    assert calls == ["POST", "GET"]

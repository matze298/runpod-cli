"""Tests for Runpod API lifecycle, log and discovery operations."""

import httpx
import pytest

from runpod_cli.errors import SubmissionRuntimeError
from runpod_cli.runpod.read_api import RunpodReadAPI


def test_pod_listing_paginates_and_omits_secrets() -> None:
    """Read each page and return only safe metadata."""
    # GIVEN two pages of Pod metadata containing private environment variables
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        last = request.url.params.get("cursor") == "page-2"
        return httpx.Response(
            200,
            json={
                "pods": [{"id": "second" if last else "first", "status": "RUNNING", "env": {"TOKEN": "secret"}}],
                "pagination": {"hasNextPage": not last, "nextCursor": None if last else "page-2"},
            },
        )

    # WHEN listing Pods
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        records = RunpodReadAPI(client, "test-key").list_pods()

    # THEN both pages are read without revealing container configuration
    assert [row["id"] for row in records] == ["first", "second"]
    assert all("env" not in row for row in records)
    assert all(request.method == "GET" for request in requests)


def test_stream_logs_yields_lines_and_reconnects_with_last_event_id() -> None:
    """Decode Runpod SSE records and send the resume cursor when requested."""
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                b'id: event-1\ndata: {"source":"stdout","line":"hello","ts":1}\n\n'
                b'id: event-2\ndata: {"source":"stderr","line":"oops","ts":2}\n\n'
            ),
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        events = list(RunpodReadAPI(client, "test-key").stream_logs("pod-1", last_event_id="event-0"))

    assert events == [
        {"id": "event-1", "source": "stdout", "line": "hello", "ts": 1},
        {"id": "event-2", "source": "stderr", "line": "oops", "ts": 2},
    ]
    assert requests[0].url.path == "/v2/pods/pod-1/logs"
    assert requests[0].headers["authorization"] == "Bearer test-key"
    assert requests[0].headers["last-event-id"] == "event-0"


def test_stream_logs_rejects_malformed_event() -> None:
    """Fail clearly instead of silently skipping invalid Runpod log events."""

    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"data: not-json\n\n")

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(SubmissionRuntimeError, match="log event"),
    ):
        list(RunpodReadAPI(client, "test-key").stream_logs("pod-1"))

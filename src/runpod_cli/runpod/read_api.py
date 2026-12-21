"""Read-only Runpod REST v2 operations."""

import json
from collections.abc import Callable, Iterable, Iterator
from typing import cast

import httpx

from runpod_cli.errors import SubmissionRuntimeError
from runpod_cli.runpod.auth import bearer_headers

LOG_STREAM_READ_TIMEOUT_SECONDS = 5.0


def _decode_log_events(lines: Iterable[str]) -> Iterator[dict[str, object]]:
    """Decode JSON data records from the SSE stream.

    Yields:
        Parsed event objects.

    """
    event_id: str | None = None
    data_lines: list[str] = []
    for line in lines:
        if not line:
            if data_lines:
                yield _parse_log_event(event_id, data_lines)
            event_id = None
            data_lines = []
        elif not line.startswith(":"):
            field, value = _consume_sse_line(line)
            if field == "id":
                event_id = value
            elif field == "data":
                data_lines.append(value)


def _consume_sse_line(line: str) -> tuple[str, str]:
    """Split one SSE field into name and value.

    Returns:
        Field name and value.
    """
    field, separator, value = line.partition(":")
    if separator and value.startswith(" "):
        value = value[1:]
    return field, value


def _parse_log_event(event_id: str | None, data_lines: list[str]) -> dict[str, object]:
    """Parse one Runpod event data payload.

    Returns:
        The parsed event.

    Raises:
        SubmissionRuntimeError: The event JSON is invalid.
    """
    try:
        payload: object = json.loads("\n".join(data_lines))
    except json.JSONDecodeError as error:
        message = "Invalid JSON in Runpod log event."
        raise SubmissionRuntimeError(message) from error
    if not isinstance(payload, dict) or not isinstance(payload.get("line"), str):
        message = "Invalid Runpod log event payload."
        raise SubmissionRuntimeError(message)
    event = cast("dict[str, object]", payload)
    return {"id": event_id, **event} if event_id is not None else event


class RunpodReadAPI:
    """Fetch account metadata without any write operations."""

    def __init__(self, client: httpx.Client, api_key: str) -> None:
        """Use an injected HTTP client and API key."""
        self.client = client
        self.api_key = api_key

    def get(self, path: str, *, scope: str, params: dict[str, str] | None = None) -> dict[str, object]:
        """Get a JSON object without reporting credentials or response bodies.

        Returns:
            The decoded JSON object.

        Raises:
            SubmissionRuntimeError: The request failed or returned invalid JSON.
        """
        try:
            response = self.client.get(
                f"https://api.runpod.io/v2/{path}",
                headers=bearer_headers(self.api_key),
                params=params,
            )
            response.raise_for_status()
            payload: object = response.json()
        except httpx.HTTPStatusError as error:
            message = f"Runpod request failed (HTTP {error.response.status_code}). Check {scope} access."
            raise SubmissionRuntimeError(message) from error
        except (httpx.RequestError, ValueError) as error:
            message = "Could not read Runpod API response."
            raise SubmissionRuntimeError(message) from error
        if not isinstance(payload, dict):
            message = "Unexpected Runpod API response."
            raise SubmissionRuntimeError(message)
        return cast("dict[str, object]", payload)

    def list_pods(self) -> list[dict[str, object]]:
        """List safe Pod metadata, following all pagination cursors.

        Returns:
            Pod metadata without secret-bearing environment or connection fields.

        Raises:
            SubmissionRuntimeError: Invalid Pod records or pagination.
        """
        result: list[dict[str, object]] = []
        params: dict[str, str] = {}
        cursors: set[str] = set()
        while True:
            data = self.get("pods", scope="pods:read", params=params)
            records = data.get("pods")
            pagination = data.get("pagination")
            if not isinstance(records, list) or not isinstance(pagination, dict):
                message = "Unexpected Runpod Pod list response."
                raise SubmissionRuntimeError(message)
            for record in cast("list[object]", records):
                if not isinstance(record, dict) or not isinstance(record.get("id"), str):
                    message = "Invalid Runpod Pod record."
                    raise SubmissionRuntimeError(message)
                pod = cast("dict[str, object]", record)
                gpu = pod.get("gpu")
                cpu = pod.get("cpu")
                compute = gpu if isinstance(gpu, dict) else cpu
                safe = {key: pod.get(key) for key in ("id", "name", "status", "cloud", "dataCenterId", "cost")}
                safe["compute"] = compute.get("id") if isinstance(compute, dict) else None
                result.append(safe)
            page = cast("dict[str, object]", pagination)
            if page.get("hasNextPage") is False:
                return result
            cursor = page.get("nextCursor")
            if page.get("hasNextPage") is not True or not isinstance(cursor, str) or not cursor or cursor in cursors:
                message = "Invalid Runpod Pod pagination cursor."
                raise SubmissionRuntimeError(message)
            cursors.add(cursor)
            params["cursor"] = cursor

    def stream_logs(
        self,
        pod_id: str,
        *,
        last_event_id: str | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> Iterator[dict[str, object]]:
        """Stream Pod log events from Runpod's server-sent event endpoint.

        Ctrl+C or closing the returned iterator closes this HTTP stream only. It
        does not alter the Pod's lifecycle. Pass the most recently received ID
        on a later call to resume the stream. An idle read timeout ends the
        current connection so callers can check completion and reconnect.

        Yields:
            Parsed Pod log events.

        Raises:
            SubmissionRuntimeError: The stream failed or contained malformed events.
        """
        headers = bearer_headers(self.api_key, {"Accept": "text/event-stream"})
        if last_event_id is not None:
            headers["Last-Event-ID"] = last_event_id
        try:
            with self.client.stream(
                "GET",
                f"https://api.runpod.io/v2/pods/{pod_id}/logs",
                headers=headers,
                timeout=httpx.Timeout(30.0, read=LOG_STREAM_READ_TIMEOUT_SECONDS),
            ) as response:
                response.raise_for_status()
                lines = _stop_when_requested(response.iter_lines(), should_stop)
                yield from _decode_log_events(lines)
        except httpx.ReadTimeout:
            return
        except httpx.HTTPStatusError as error:
            message = f"Runpod log stream failed (HTTP {error.response.status_code}). Check pods:read access."
            raise SubmissionRuntimeError(message) from error
        except httpx.RequestError as error:
            message = "Could not read Runpod Pod log stream."
            raise SubmissionRuntimeError(message) from error


def _stop_when_requested(lines: Iterable[str], should_stop: Callable[[], bool] | None) -> Iterator[str]:
    """Stop reading an SSE stream when its caller's completion condition is met.

    Yields:
        Each input line until completion is requested.
    """
    for line in lines:
        yield line
        if should_stop is not None and (not line or line.startswith(":")) and should_stop():
            return

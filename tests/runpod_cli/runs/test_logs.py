"""Tests for the live run log watcher."""

from collections.abc import Callable, Iterator

import httpx
import pytest

from runpod_cli.runs import logs


def test_stream_pod_logs_stops_after_result_is_stored(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Stop the local stream once the run's completion object appears."""
    # GIVEN a log stream whose Pod completes as the final event arrives
    completed = False

    class ReadAPI:
        def __init__(self, _client: httpx.Client, _api_key: str) -> None:
            pass

        @staticmethod
        def stream_logs(
            _pod_id: str,
            *,
            last_event_id: str | None,
            should_stop: Callable[[], bool] | None,
        ) -> Iterator[dict[str, object]]:
            assert last_event_id is None
            assert should_stop is not None
            yield {"id": "event-1", "source": "container", "line": "Hello from Runpod!"}
            nonlocal completed
            completed = True

    monkeypatch.setattr(logs, "RunpodReadAPI", ReadAPI)

    # WHEN logs are watched until the result object is stored
    with httpx.Client() as client:
        logs.stream_pod_logs(client, "api-key", "pod-1", is_complete=lambda: completed)

    # THEN the final line is rendered and the watcher reports completion
    output = capsys.readouterr().out
    assert "📦 Hello from Runpod!" in output
    assert "✅ Run finished; results are stored." in output

"""Render live Pod log events for detached runs."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from rich.console import Console
from rich.text import Text

from runpod_cli.runpod.read_api import RunpodReadAPI

if TYPE_CHECKING:
    from collections.abc import Callable

    import httpx


LOG_COMPLETION_POLL_SECONDS = 2.0
LOG_RECONNECT_DELAY_SECONDS = 0.25


def stream_pod_logs(client: httpx.Client, api_key: str, pod_id: str, *, is_complete: Callable[[], bool]) -> None:
    """Print Pod logs and stop once its result archive is stored."""
    api = RunpodReadAPI(client, api_key)
    last_event_id: str | None = None
    last_checked_at = 0.0

    def should_stop() -> bool:
        nonlocal last_checked_at
        now = time.monotonic()
        if now - last_checked_at < LOG_COMPLETION_POLL_SECONDS:
            return False
        last_checked_at = now
        return is_complete()

    while not is_complete():
        for event in api.stream_logs(pod_id, last_event_id=last_event_id, should_stop=should_stop):
            event_id = event.get("id")
            if isinstance(event_id, str):
                last_event_id = event_id
            source = event.get("source")
            icon, style = ("⚙️", "yellow") if source == "system" else ("📦", "cyan")
            Console().print(Text(f"{icon} ", style=style) + Text(str(event.get("line", ""))))
        if is_complete():
            break
        time.sleep(LOG_RECONNECT_DELAY_SECONDS)
    Console().print(Text("✅ Run finished; results are stored.", style="green"))

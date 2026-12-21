"""Render live Pod log events for detached runs."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.console import Console

from runpod_cli.runpod.read_api import RunpodReadAPI

if TYPE_CHECKING:
    import httpx


def stream_pod_logs(client: httpx.Client, api_key: str, pod_id: str) -> None:
    """Print live Pod stdout and stderr until the stream ends."""
    for event in RunpodReadAPI(client, api_key).stream_logs(pod_id):
        stream = Console(stderr=event.get("source") == "stderr").file
        stream.write(str(event.get("line", "")) + "\n")
        stream.flush()

"""CLI commands for listing, watching, and retrieving detached runs."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import httpx
import typer
from rich.console import Console
from rich.table import Table

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError
from runpod_cli.read_api import RunpodReadAPI
from runpod_cli.run_archive import download_run
from runpod_cli.run_logs import stream_pod_logs
from runpod_cli.storage import RunStorage

app = typer.Typer(help="List and retrieve detached runs.")


def _read_request(storage: RunStorage, run_id: str) -> dict[str, object]:
    """Read and validate the run request record.

    Returns:
        The run request fields.

    Raises:
        SubmissionRuntimeError: The request record is invalid.
    """
    try:
        record: object = json.loads(storage.get(f"{storage.run_prefix(run_id)}request.json"))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        message = "Run request record is invalid."
        raise SubmissionRuntimeError(message) from error
    if not isinstance(record, dict) or not isinstance(record.get("run_id"), str):
        message = "Run request record is invalid."
        raise SubmissionRuntimeError(message)
    if not all(isinstance(key, str) for key in record):
        message = "Run request record is invalid."
        raise SubmissionRuntimeError(message)
    return {key: value for key, value in record.items() if isinstance(key, str)}


def _require_pod_id(record: dict[str, object]) -> str:
    """Return the Pod ID from a completed create binding.

    Raises:
        SubmissionRuntimeError: The record has no bound Pod ID.
    """
    pod_id = record.get("pod_id")
    if not isinstance(pod_id, str):
        message = "Run record is missing the Pod ID."
        raise SubmissionRuntimeError(message)
    return pod_id


@app.command()
def watch(run_id: str) -> None:
    """Watch a detached run's Pod logs; Ctrl+C leaves the workload running.

    Raises:
        BadParameter: Required Runpod credentials are missing.
        Exit: The run record or Runpod API request is invalid.
    """
    storage = RunStorage.from_environment()
    api_key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not api_key:
        message = "Set RUNPOD_API_KEY with pods:read scope to stream this run."
        raise typer.BadParameter(message)
    try:
        pod_id = _require_pod_id(_read_request(storage, run_id))
        with httpx.Client(timeout=30.0) as client:
            stream_pod_logs(client, api_key, pod_id)
    except KeyboardInterrupt:
        typer.echo("Stopped watching locally; the Runpod Pod continues.")
    except SubmissionRuntimeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command("list")
def list_runs() -> None:
    """List detached runs stored in R2."""
    storage = RunStorage.from_environment()
    table = Table(title="Detached Runpod runs")
    for column in ("Run ID", "Pod ID", "Status", "Created"):
        table.add_column(column)
    for key in storage.list_request_keys():
        run_id = key.removeprefix("runs/").removesuffix("/request.json")
        record = _read_request(storage, run_id)
        state = "COMPLETE" if storage.exists(f"runs/{run_id}/result.tar.gz") else "RUNNING / INCOMPLETE"
        table.add_row(run_id, str(record.get("pod_id") or "Unknown"), state, str(record.get("created_at", "Unknown")))
    Console().print(table)


@app.command()
def status(run_id: str) -> None:
    """Show whether a detached run has a result archive.

    Raises:
        BadParameter: Required Runpod credentials are missing.
        Exit: The Runpod API request failed.
    """
    storage = RunStorage.from_environment()
    if storage.exists(f"{storage.run_prefix(run_id)}result.tar.gz"):
        typer.echo(f"{run_id}: COMPLETE")
        return
    record = _read_request(storage, run_id)
    pod_id = record.get("pod_id")
    if not isinstance(pod_id, str):
        typer.echo(f"{run_id}: SUBMITTING")
        return
    api_key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not api_key:
        msg = "Set RUNPOD_API_KEY with pods:read scope to check this run's Pod."
        raise typer.BadParameter(msg)
    try:
        with httpx.Client(timeout=20.0) as client:
            pod = RunpodReadAPI(client, api_key).get(f"pods/{pod_id}", scope="pods:read")
    except SubmissionRuntimeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(f"{run_id}: {pod.get('status', 'UNKNOWN')} (Pod {pod_id}; result not uploaded)")


@app.command()
def download(
    run_id: str,
    *,
    delete: Annotated[bool, typer.Option("--delete", help="Delete cloud objects after verified download.")] = False,
    output_dir: Annotated[Path, typer.Option(file_okay=False, help="Parent directory for extracted results.")] = Path(
        "runpod-runs"
    ),
) -> None:
    """Verify and download a result archive.

    Raises:
        Exit: The archive is invalid or remote storage failed.
    """
    storage = RunStorage.from_environment()
    try:
        target = download_run(storage, run_id, output_dir, delete=delete)
    except (SubmissionError, SubmissionRuntimeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(f"Downloaded {run_id} to {target}")
    if delete:
        typer.echo("Deleted the remote run objects.")


@app.command()
def delete(
    run_id: str,
    *,
    yes: Annotated[bool, typer.Option("--yes", help="Skip the confirmation prompt.")] = False,
) -> None:
    """Delete one run's exact object prefix.

    Raises:
        Abort: The confirmation was declined.
        Exit: Remote storage failed.
    """
    storage = RunStorage.from_environment()
    if not yes and not typer.confirm(f"Delete all cloud objects for run {run_id}?"):
        raise typer.Abort
    try:
        removed = storage.delete_run(run_id)
    except (SubmissionError, SubmissionRuntimeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(f"Deleted {removed} object(s) for {run_id}.")

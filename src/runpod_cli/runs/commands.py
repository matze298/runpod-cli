"""CLI commands for listing, watching, and retrieving detached runs."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, cast

import httpx
import typer
from rich.console import Console
from rich.table import Table

from runpod_cli.errors import SubmissionRuntimeError
from runpod_cli.runpod.read_api import RunpodReadAPI
from runpod_cli.runs.logs import stream_pod_logs
from runpod_cli.storage.archive import download_run_result_from_storage
from runpod_cli.storage.factory import create_storage_provider
from runpod_cli.storage.settings import OutputStorageSettings

if TYPE_CHECKING:
    from runpod_cli.storage.provider import StorageProvider

app = typer.Typer(help="List and retrieve detached runs.")


def _output_storage() -> StorageProvider:
    """Build the configured provider for durable run outputs.

    Returns:
        The storage provider for output objects.
    """
    environment = dict(os.environ)
    return create_storage_provider(OutputStorageSettings.from_environment(environment), environment)


def _read_request(storage: StorageProvider, run_id: str) -> dict[str, object]:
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
    if not isinstance(record, dict) or record.get("run_id") != run_id:
        message = "Run request record is invalid."
        raise SubmissionRuntimeError(message)
    return cast("dict[str, object]", record)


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
    """
    storage = _output_storage()
    api_key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not api_key:
        message = "Set RUNPOD_API_KEY with pods:read scope to stream this run."
        raise typer.BadParameter(message)
    try:
        pod_id = _require_pod_id(_read_request(storage, run_id))
        with httpx.Client(timeout=30.0) as client:
            result_key = f"{storage.run_prefix(run_id)}result.tar.gz"
            stream_pod_logs(client, api_key, pod_id, is_complete=lambda: storage.exists(result_key))
    except KeyboardInterrupt:
        typer.echo("Stopped watching locally; the Runpod Pod continues.")


@app.command("list-stored")
def list_stored_runs() -> None:
    """List detached run records stored in R2."""
    storage = _output_storage()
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
    """
    storage = _output_storage()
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
    with httpx.Client(timeout=20.0) as client:
        pod = RunpodReadAPI(client, api_key).get(f"pods/{pod_id}", scope="pods:read")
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
    """Verify and download a result archive."""
    storage = _output_storage()
    target = download_run_result_from_storage(storage, run_id, output_dir, delete_after_download=delete)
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
    """
    storage = _output_storage()
    if not yes and not typer.confirm(f"Delete all cloud objects for run {run_id}?"):
        raise typer.Abort
    removed = storage.delete_run(run_id)
    typer.echo(f"Deleted {removed} object(s) for {run_id}.")

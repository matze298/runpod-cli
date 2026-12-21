"""Detached Runpod submission command."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import httpx
import typer
from rich.console import Console

from runpod_cli.errors import SubmissionInputError
from runpod_cli.runpod.auth import resolve_api_key
from runpod_cli.runpod.config import resolve_submission_values
from runpod_cli.runs.logs import stream_pod_logs
from runpod_cli.runs.service import submit_run
from runpod_cli.storage.r2 import R2Storage
from runpod_cli.submission import prepare_submission

if TYPE_CHECKING:
    from runpod_cli.options import SubmissionOptions
    from runpod_cli.storage.backend import RunStorage


# ruff: ignore[too-many-parameters, too-many-positional-parameters, boolean-positional-parameter-default] - CLI wrapper.
def submit_command(
    context: typer.Context,
    project_dir: Annotated[Path, typer.Option(file_okay=False, help="Project directory to package.")] = Path(),
    image: Annotated[str | None, typer.Option(help="Digest-pinned container image.")] = None,
    gpu_type: Annotated[str | None, typer.Option(help="Runpod GPU type ID.")] = None,
    max_runtime_minutes: Annotated[
        int,
        typer.Option("--max-runtime-minutes", min=1, help="Maximum workload runtime in minutes."),
    ] = 360,
    watch: Annotated[bool, typer.Option("--watch", help="Stream live Pod logs until completion or Ctrl+C.")] = False,
) -> None:
    """Submit a detached run and optionally watch its live Pod log stream.

    Raises:
        BadParameter: Local inputs or configuration are invalid.
    """
    env = os.environ if not isinstance(context.obj, dict) else context.obj
    try:
        api_key = resolve_api_key(env)
        image_ref, gpu_type_id = resolve_submission_values(env, image=image, gpu_type=gpu_type)
    except SubmissionInputError as error:
        raise typer.BadParameter(str(error)) from error
    runtime_seconds = max_runtime_minutes * 60
    storage = R2Storage.from_environment(dict(env))
    try:
        with prepare_submission(project_dir, image_ref, gpu_type_id) as options:
            _submit_and_watch(
                storage,
                options,
                api_key=api_key,
                max_runtime_seconds=runtime_seconds,
                watch=watch,
            )
    except SubmissionInputError as error:
        raise typer.BadParameter(str(error)) from error


def _submit_and_watch(
    storage: RunStorage,
    options: SubmissionOptions,
    *,
    api_key: str,
    max_runtime_seconds: int,
    watch: bool,
) -> None:
    """Create the source bundle, submit the run, and optionally stream logs."""
    with httpx.Client(timeout=30.0) as client:
        run_id, pod_id = submit_run(
            storage,
            client,
            options,
            api_key=api_key,
            max_runtime_seconds=max_runtime_seconds,
        )
        pod_url = f"https://console.runpod.io/pods?id={pod_id}"
        typer.echo(f"Submitted detached run {run_id} (Pod {pod_id})")
        Console().print(f"Runpod console: [link={pod_url}]{pod_url}[/link]")
        if watch:
            try:
                result_key = f"{storage.run_prefix(run_id)}result.tar.gz"
                stream_pod_logs(client, api_key, pod_id, is_complete=lambda: storage.exists(result_key))
            except KeyboardInterrupt:
                typer.echo("Stopped watching locally; the Runpod Pod continues.")

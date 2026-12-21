"""Detached Runpod submission command."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import httpx
import typer
from rich.console import Console

from runpod_cli.detached.logs import stream_pod_logs
from runpod_cli.detached.service import submit_detached
from runpod_cli.errors import SubmissionInputError
from runpod_cli.options import SubmissionOptions
from runpod_cli.runpod.config import resolve_submission_config
from runpod_cli.storage.r2 import R2Storage
from runpod_cli.submission import PreparedProject, prepare_project

if TYPE_CHECKING:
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
        runpod_config = resolve_submission_config(env, image=image, gpu_type=gpu_type)
    except SubmissionInputError as error:
        raise typer.BadParameter(str(error)) from error
    runtime_seconds = max_runtime_minutes * 60
    storage = R2Storage.from_environment(dict(env))
    try:
        with prepare_project(project_dir) as project:
            _submit_and_watch(
                storage,
                project,
                api_key=runpod_config.api_key,
                image_ref=runpod_config.image_ref,
                gpu_type_id=runpod_config.gpu_type_id,
                max_runtime_seconds=runtime_seconds,
                watch=watch,
            )
    except SubmissionInputError as error:
        raise typer.BadParameter(str(error)) from error


# ruff: ignore[too-many-parameters] - command-specific context.
def _submit_and_watch(
    storage: RunStorage,
    project: PreparedProject,
    *,
    api_key: str,
    image_ref: str,
    gpu_type_id: str,
    max_runtime_seconds: int,
    watch: bool,
) -> None:
    """Create the source bundle, submit the run, and optionally stream logs."""
    with httpx.Client(timeout=30.0) as client:
        run_id, pod_id = submit_detached(
            storage,
            client,
            SubmissionOptions(
                project_dir=project.project_dir,
                source_archive_path=project.source_archive_path,
                bootstrap_script_path=project.bootstrap_script_path,
                image_ref=image_ref,
                gpu_type_id=gpu_type_id,
            ),
            api_key=api_key,
            max_runtime_seconds=max_runtime_seconds,
        )
        pod_url = f"https://console.runpod.io/pods?id={pod_id}"
        typer.echo(f"Submitted detached run {run_id} (Pod {pod_id})")
        Console().print(f"Runpod console: [link={pod_url}]{pod_url}[/link]")
        if watch:
            try:
                stream_pod_logs(client, api_key, pod_id)
            except KeyboardInterrupt:
                typer.echo("Stopped watching locally; the Runpod Pod continues.")

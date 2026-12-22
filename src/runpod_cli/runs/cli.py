"""Detached Runpod submission command."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import httpx
import typer
from rich.console import Console

from runpod_cli.errors import SubmissionError
from runpod_cli.experiments import load_experiment, resolve_experiment_values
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
    experiment: Annotated[str | None, typer.Option(help="Named experiment from project runpod.yaml.")] = None,
    image: Annotated[str | None, typer.Option(help="Digest-pinned container image.")] = None,
    gpu_type: Annotated[str | None, typer.Option(help="Runpod GPU type ID.")] = None,
    max_runtime_minutes: Annotated[
        int | None,
        typer.Option("--max-runtime-minutes", min=1, help="Maximum workload runtime in minutes."),
    ] = None,
    container_disk_gb: Annotated[
        int | None,
        typer.Option("--container-disk-gb", min=1, help="Ephemeral container disk size in GB."),
    ] = None,
    watch: Annotated[bool, typer.Option("--watch", help="Stream live Pod logs until completion or Ctrl+C.")] = False,
) -> None:
    """Submit a detached run and optionally watch its live Pod log stream.

    Raises:
        BadParameter: Local inputs or configuration are invalid.
    """
    env = os.environ if not isinstance(context.obj, dict) else context.obj
    resolved = None
    try:  # ruff: ignore[too-many-statements-in-try-clause] - resolve experiment and legacy CLI settings before side effects.
        api_key = resolve_api_key(env)
        if experiment is not None:
            loaded = load_experiment(project_dir, experiment)
            resolved = resolve_experiment_values(
                loaded,
                env,
                image=image,
                gpu_type=gpu_type,
                container_disk_gb=container_disk_gb,
                max_runtime_minutes=max_runtime_minutes,
            )
            image_ref, gpu_type_id = resolved.image_ref or "", resolved.gpu_type_id or ""
            container_disk_gb = resolved.container_disk_gb
            runtime_minutes = resolved.max_runtime_minutes
        else:
            image_ref, gpu_type_id = resolve_submission_values(env, image=image, gpu_type=gpu_type)
            container_disk_gb = container_disk_gb or 50
            runtime_minutes = max_runtime_minutes or 360
    except SubmissionError as error:
        raise typer.BadParameter(str(error)) from error
    runtime_seconds = runtime_minutes * 60
    storage = R2Storage.from_environment(dict(env))
    try:
        with prepare_submission(
            project_dir,
            image_ref,
            gpu_type_id,
            container_disk_gb=container_disk_gb,
            experiment=experiment,
            experiment_config_path=resolved.config_path if resolved is not None else None,
            dataset_selector=resolved.dataset if resolved is not None else None,
            dataset_prefix=env.get("R2_DATASET_PREFIX"),
        ) as options:
            _submit_and_watch(
                storage,
                options,
                api_key=api_key,
                max_runtime_seconds=runtime_seconds,
                watch=watch,
            )
    except SubmissionError as error:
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

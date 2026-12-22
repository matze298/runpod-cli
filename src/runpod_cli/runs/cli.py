"""Detached Runpod submission command."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import httpx
import typer
from rich.console import Console

from runpod_cli.datasets.factory import create_dataset_provider
from runpod_cli.errors import SubmissionError
from runpod_cli.experiments import load_experiment
from runpod_cli.options import resolve_experiment_config_path
from runpod_cli.runpod.auth import resolve_api_key
from runpod_cli.runpod.config import resolve_submission_values
from runpod_cli.runs.logs import stream_pod_logs
from runpod_cli.runs.service import submit_run
from runpod_cli.storage.factory import create_storage_provider
from runpod_cli.storage.settings import OutputStorageSettings
from runpod_cli.submission import prepare_submission

if TYPE_CHECKING:
    from runpod_cli.datasets.base import DatasetProvider
    from runpod_cli.options import SubmissionOptions
    from runpod_cli.storage.provider import StorageProvider


# ruff: ignore[too-many-parameters, too-many-positional-parameters, boolean-positional-parameter-default] - CLI wrapper.
def submit_command(
    context: typer.Context,
    project_dir: Annotated[Path, typer.Option(file_okay=False, help="Project directory to package.")] = Path(),
    experiment: Annotated[str | None, typer.Option(help="Named experiment from project configuration.")] = None,
    experiment_config: Annotated[
        Path | None,
        typer.Option("--experiment-config", help="Experiment config file (default: RUNPOD_CONFIG or runpod.yaml)."),
    ] = None,
    image: Annotated[str | None, typer.Option(help="Digest-pinned container image.")] = None,
    gpu_type: Annotated[str | None, typer.Option(help="Runpod GPU type ID.")] = None,
    max_runtime_minutes: Annotated[
        int | None,
        typer.Option("--max-runtime-minutes", min=1, help="Override profile runtime; defaults to 360 minutes."),
    ] = None,
    container_disk_gb: Annotated[
        int | None,
        typer.Option("--container-disk-gb", min=1, help="Override profile disk size; defaults to 50 GB."),
    ] = None,
    watch: Annotated[bool, typer.Option("--watch", help="Stream live Pod logs until completion or Ctrl+C.")] = False,
) -> None:
    """Submit a detached run and optionally watch its live Pod log stream.

    Raises:
        BadParameter: Local inputs or configuration are invalid.
    """
    env = os.environ if not isinstance(context.obj, dict) else context.obj
    try:  # ruff: ignore[too-many-statements-in-try-clause] - translate submission input errors at the CLI boundary.
        api_key = resolve_api_key(env)
        resolved = None
        if experiment is not None:
            resolved = load_experiment(
                project_dir,
                experiment,
                env,
                experiment_config_path=resolve_experiment_config_path(project_dir, experiment_config, env),
                image=image,
                gpu_type=gpu_type,
                container_disk_gb=container_disk_gb,
                max_runtime_minutes=max_runtime_minutes,
            )
            image_ref, gpu_type_id = resolved.image_ref, resolved.gpu_type_id
        else:
            image_ref, gpu_type_id = resolve_submission_values(env, image=image, gpu_type=gpu_type)
        disk_gb = resolved.container_disk_gb if resolved is not None else (container_disk_gb or 50)
        runtime_minutes = resolved.max_runtime_minutes if resolved is not None else (max_runtime_minutes or 360)
        dataset = (
            create_dataset_provider(resolved.dataset, dict(env))
            if resolved is not None and resolved.dataset is not None
            else None
        )
        storage = create_storage_provider(OutputStorageSettings.from_environment(env), dict(env))
        with prepare_submission(
            project_dir,
            image_ref,
            gpu_type_id,
            container_disk_gb=disk_gb,
            experiment=experiment,
            experiment_config_path=resolved.config_path if resolved is not None else None,
        ) as options:
            _submit_and_watch(
                storage,
                options,
                api_key=api_key,
                max_runtime_seconds=runtime_minutes * 60,
                watch=watch,
                dataset=dataset,
            )
    except SubmissionError as error:
        raise typer.BadParameter(str(error)) from error


def _submit_and_watch(  # ruff: ignore[too-many-parameters] - optional dataset joins the established submit inputs.
    storage: StorageProvider,
    options: SubmissionOptions,
    *,
    api_key: str,
    max_runtime_seconds: int,
    watch: bool,
    dataset: DatasetProvider | None = None,
) -> None:
    """Create the source bundle, submit the run, and optionally stream logs."""
    with httpx.Client(timeout=30.0) as client:
        run_id, pod_id = submit_run(
            storage,
            client,
            options,
            api_key=api_key,
            max_runtime_seconds=max_runtime_seconds,
            dataset=dataset,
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

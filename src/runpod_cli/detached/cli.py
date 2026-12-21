"""Detached Runpod submission command."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import httpx
import typer
from rich.console import Console

from runpod_cli.detached.logs import stream_pod_logs
from runpod_cli.detached.service import submit_detached
from runpod_cli.images import is_digest_pinned
from runpod_cli.options import SubmissionOptions
from runpod_cli.source import build_source_archive
from runpod_cli.storage.r2 import R2Storage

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
    api_key = env.get("RUNPOD_API_KEY", "").strip()
    image_ref = (image or env.get("RUNPOD_IMAGE", "")).strip()
    gpu = (gpu_type or env.get("RUNPOD_GPU_TYPE", "")).strip()
    if not api_key or not image_ref or not gpu:
        message = "Set RUNPOD_API_KEY, RUNPOD_IMAGE and RUNPOD_GPU_TYPE or pass CLI options."
        raise typer.BadParameter(message)
    bootstrap = project_dir / "runpod_bootstrap.sh"
    if not (project_dir / "pyproject.toml").is_file() or not bootstrap.is_file():
        message = "Project needs pyproject.toml and runpod_bootstrap.sh."
        raise typer.BadParameter(message)

    if not is_digest_pinned(image_ref):
        message = "Runpod image must be pinned by an @sha256: digest."
        raise typer.BadParameter(message)
    runtime_seconds = max_runtime_minutes * 60
    storage = R2Storage.from_environment(dict(env))
    _submit_and_watch(
        storage,
        project_dir=project_dir.resolve(),
        bootstrap_script=bootstrap.resolve(),
        api_key=api_key,
        image_ref=image_ref,
        gpu_type_id=gpu,
        max_runtime_seconds=runtime_seconds,
        watch=watch,
    )


# ruff: ignore[too-many-parameters] - command-specific context.
def _submit_and_watch(
    storage: RunStorage,
    *,
    project_dir: Path,
    bootstrap_script: Path,
    api_key: str,
    image_ref: str,
    gpu_type_id: str,
    max_runtime_seconds: int,
    watch: bool,
) -> None:
    """Create the source bundle, submit the run, and optionally stream logs."""
    with tempfile.TemporaryDirectory(prefix="runpod-detached-") as temp_dir:
        archive = build_source_archive(project_dir, Path(temp_dir) / "source.tar.gz")
        with httpx.Client(timeout=30.0) as client:
            run_id, pod_id = submit_detached(
                storage,
                client,
                SubmissionOptions(
                    project_dir=project_dir,
                    source_archive_path=archive,
                    bootstrap_script_path=bootstrap_script,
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

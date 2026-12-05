"""Typer command-line entry point for Runpod submissions."""

import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Annotated, cast

import typer

from runpod_cli.runner import DEFAULT_REMOTE_WORKDIR, SubmissionOptions, is_digest_pinned, submit
from runpod_cli.sdk import RunpodSDKManager
from runpod_cli.source import build_source_archive
from runpod_cli.ssh import RunpodSSHTransport

if TYPE_CHECKING:
    from collections.abc import Mapping

DEFAULT_BOOTSTRAP_SCRIPT = """#!/bin/sh
set -eu
uv_bin=${RUNPOD_CLI_UV:-uv}
"$uv_bin" sync --locked --inexact --no-dev
exec "$uv_bin" run --locked --no-sync -- "$@"
"""


def _validate_remote_paths(remote_output_dir: str, remote_staging_dir: str, remote_workdir: str) -> None:
    for value in (remote_output_dir, remote_staging_dir):
        path = PurePosixPath(value)
        if not path.is_absolute() or path == PurePosixPath("/") or ".." in path.parts:
            message = "Remote output and staging directories must be absolute non-root paths without '..'."
            raise typer.BadParameter(message)
    if not PurePosixPath(remote_workdir).is_absolute():
        message = "Remote working directory must be absolute."
        raise typer.BadParameter(message)


def submit_command(  # ruff: ignore[too-many-arguments, too-many-positional-arguments] - CLI options.
    context: typer.Context,
    project_dir: Annotated[
        Path,
        typer.Option(file_okay=False, show_default=True, help="Local project directory to package as source."),
    ] = Path(),
    image: Annotated[str | None, typer.Option(help="Digest-pinned container image (or RUNPOD_IMAGE).")] = None,
    template_id: Annotated[
        str | None,
        typer.Option(help="Optional Runpod template ID for container settings (or RUNPOD_TEMPLATE_ID)."),
    ] = None,
    gpu_type: Annotated[str | None, typer.Option(help="Runpod GPU type ID (or RUNPOD_GPU_TYPE).")] = None,
    output_dir: Annotated[Path, typer.Option(file_okay=False, show_default=True)] = Path("runpod-output"),
    remote_output_dir: Annotated[
        str, typer.Option(envvar="RUNPOD_REMOTE_OUTPUT_DIR", show_default=True)
    ] = "/runpod-outputs",
    remote_workdir: Annotated[str, typer.Option(envvar="RUNPOD_REMOTE_WORKDIR", show_default=True)] = str(
        DEFAULT_REMOTE_WORKDIR
    ),
    remote_python: Annotated[str, typer.Option(envvar="RUNPOD_REMOTE_PYTHON", show_default=True)] = "python",
    remote_uv: Annotated[str, typer.Option(envvar="RUNPOD_REMOTE_UV", show_default=True)] = "uv",
    bootstrap_script: Annotated[
        Path | None,
        typer.Option(
            envvar="RUNPOD_BOOTSTRAP_SCRIPT",
            file_okay=True,
            dir_okay=False,
            exists=True,
            readable=True,
            help="Override the remote bootstrap script.",
        ),
    ] = None,
    remote_staging_dir: Annotated[
        str,
        typer.Option(envvar="RUNPOD_REMOTE_STAGING_DIR", show_default=True),
    ] = "/runpod-cli-staging",
    container_disk_gb: Annotated[int, typer.Option(min=1, show_default=True)] = 50,
    startup_timeout: Annotated[
        float | None,
        typer.Option(help="Optional startup deadline in seconds; waits indefinitely by default."),
    ] = None,
    command: Annotated[list[str] | None, typer.Argument()] = None,
) -> None:
    """Run COMMAND remotely, retrieve outputs, and stop the Pod for inspection.

    Raises:
        BadParameter: If required settings or paths are invalid.
    """
    env = os.environ if context.obj is None else cast("Mapping[str, str]", context.obj)
    if not command:
        message = "provide a command after '--'."
        raise typer.BadParameter(message)
    if startup_timeout is not None and startup_timeout <= 0:
        message = "startup timeout must be greater than zero when set."
        raise typer.BadParameter(message)

    image_ref = image or env.get("RUNPOD_IMAGE", "")
    if not image_ref:
        message = "set --image or RUNPOD_IMAGE to a digest-pinned base image."
        raise typer.BadParameter(message)
    template_id = template_id or env.get("RUNPOD_TEMPLATE_ID", "")
    template_id = template_id.strip() or None
    gpu_type_id = gpu_type or env.get("RUNPOD_GPU_TYPE", "")
    if not gpu_type_id.strip():
        message = "set --gpu-type or RUNPOD_GPU_TYPE."
        raise typer.BadParameter(message)
    api_key = env.get("RUNPOD_API_KEY", "")
    if not api_key:
        message = "set RUNPOD_API_KEY before submitting a Pod."
        raise typer.BadParameter(message)
    if not is_digest_pinned(image_ref):
        message = "Runpod image must be pinned by an @sha256: digest."
        raise typer.BadParameter(message)
    if not (project_dir / "pyproject.toml").is_file():
        message = f"project directory has no pyproject.toml: {project_dir}"
        raise typer.BadParameter(message)

    _validate_remote_paths(remote_output_dir, remote_staging_dir, remote_workdir)

    with tempfile.TemporaryDirectory(prefix="runpod-submit-") as temp_dir:
        temp_path = Path(temp_dir)
        source_archive_path = build_source_archive(project_dir, temp_path / "project.tar.gz")
        if bootstrap_script is None:
            bootstrap_script_path = temp_path / "bootstrap.sh"
            bootstrap_script_path.write_text(DEFAULT_BOOTSTRAP_SCRIPT, encoding="utf-8")
        else:
            bootstrap_script_path = bootstrap_script.resolve()
        submission_options = SubmissionOptions(
            project_dir=project_dir.resolve(),
            source_archive_path=source_archive_path,
            bootstrap_script_path=bootstrap_script_path,
            image_ref=image_ref,
            template_id=template_id,
            gpu_type_id=gpu_type_id,
            command=tuple(command),
            output_dir=output_dir.resolve(),
            remote_output_dir=PurePosixPath(remote_output_dir),
            remote_staging_dir=PurePosixPath(remote_staging_dir),
            remote_workdir=PurePosixPath(remote_workdir),
            container_disk_gb=container_disk_gb,
            startup_timeout_seconds=startup_timeout,
        )
        typer.echo(
            f"Image: {submission_options.image_ref}\n"
            f"GPU: {submission_options.gpu_type_id}\n"
            f"Project: {submission_options.project_dir}\n"
            f"Command: {' '.join(submission_options.command)}"
        )
        transport = RunpodSSHTransport(
            workdir=PurePosixPath(remote_workdir),
            python=remote_python,
            uv=remote_uv,
            staging_dir=PurePosixPath(remote_staging_dir),
        )
        context.exit(submit(submission_options, manager=RunpodSDKManager(api_key), transport=transport))

"""Typer command-line entry point for Runpod submissions."""

import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Annotated, cast

import typer

from runpod_cli.runner import SubmissionOptions, is_digest_pinned, submit
from runpod_cli.sdk import RunpodSDKManager
from runpod_cli.ssh import RunpodSSHTransport
from runpod_cli.wheel import build_wheel

if TYPE_CHECKING:
    from collections.abc import Mapping


def _validate_remote_paths(remote_output_dir: str, remote_staging_dir: str, remote_workdir: str) -> None:
    for value in (remote_output_dir, remote_staging_dir):
        path = PurePosixPath(value)
        if not path.is_absolute() or path == PurePosixPath("/") or ".." in path.parts:
            message = "Remote output and staging directories must be absolute non-root paths without '..'."
            raise typer.BadParameter(message)
    if not PurePosixPath(remote_workdir).is_absolute():
        message = "Remote working directory must be absolute."
        raise typer.BadParameter(message)


def _integer_setting(  # ruff: ignore[too-many-arguments] - generic setting parser.
    option_value: int | None,
    env: "Mapping[str, str]",
    env_name: str,
    *,
    default: int,
    minimum: int,
    label: str,
) -> int:
    value = option_value
    if value is None:
        raw_value = env.get(env_name, "").strip()
        if not raw_value:
            return default
        try:
            value = int(raw_value)
        except ValueError as error:
            message = f"{env_name} must be an integer."
            raise typer.BadParameter(message) from error
    if value < minimum:
        message = f"{label} must be at least {minimum}."
        raise typer.BadParameter(message)
    return value


def submit_command(  # ruff: ignore[too-many-arguments, too-many-positional-arguments, complex-structure, too-many-branches, too-many-statements] - CLI options.
    context: typer.Context,
    project_dir: Annotated[
        Path,
        typer.Option(file_okay=False, show_default=True, help="Local project directory to package as a wheel."),
    ] = Path(),
    image: Annotated[str | None, typer.Option(help="Digest-pinned container image (or RUNPOD_IMAGE).")] = None,
    template_id: Annotated[
        str | None,
        typer.Option(help="Runpod template ID with container settings (or RUNPOD_TEMPLATE_ID)."),
    ] = None,
    gpu_type: Annotated[str | None, typer.Option(help="Runpod GPU type ID (or RUNPOD_GPU_TYPE).")] = None,
    cpu_type: Annotated[str | None, typer.Option(help="Runpod CPU instance ID (or RUNPOD_CPU_TYPE_ID).")] = None,
    gpu_count: Annotated[int | None, typer.Option(help="Number of GPUs requested.")] = None,
    volume_in_gb: Annotated[int | None, typer.Option(help="Persistent volume size in GB.")] = None,
    output_dir: Annotated[Path, typer.Option(file_okay=False, show_default=True)] = Path("runpod-output"),
    remote_output_dir: Annotated[
        str, typer.Option(envvar="RUNPOD_REMOTE_OUTPUT_DIR", show_default=True)
    ] = "/runpod-outputs",
    remote_workdir: Annotated[str, typer.Option(envvar="RUNPOD_REMOTE_WORKDIR", show_default=True)] = "/",
    remote_python: Annotated[str, typer.Option(envvar="RUNPOD_REMOTE_PYTHON", show_default=True)] = "python",
    remote_uv: Annotated[str, typer.Option(envvar="RUNPOD_REMOTE_UV", show_default=True)] = "uv",
    remote_staging_dir: Annotated[
        str,
        typer.Option(envvar="RUNPOD_REMOTE_STAGING_DIR", show_default=True),
    ] = "/runpod-cli-staging",
    container_disk_gb: Annotated[int, typer.Option(min=1, show_default=True)] = 50,
    startup_timeout: Annotated[float, typer.Option(show_default=True)] = 300.0,
    command: Annotated[list[str] | None, typer.Argument()] = None,
) -> None:
    """Run COMMAND remotely, retrieve outputs, and delete the fresh Pod.

    Raises:
        BadParameter: If required settings or paths are invalid.
    """
    env = os.environ if context.obj is None else cast("Mapping[str, str]", context.obj)
    if not command:
        message = "provide a command after '--'."
        raise typer.BadParameter(message)
    if startup_timeout <= 0:
        message = "startup timeout must be greater than zero."
        raise typer.BadParameter(message)

    image_ref = image or env.get("RUNPOD_IMAGE", "")
    if not image_ref:
        message = "set --image or RUNPOD_IMAGE to a digest-pinned base image."
        raise typer.BadParameter(message)
    template_id = template_id or env.get("RUNPOD_TEMPLATE_ID", "")
    if not template_id.strip():
        message = "set --template-id or RUNPOD_TEMPLATE_ID for container configuration."
        raise typer.BadParameter(message)
    if gpu_type is not None and cpu_type is not None:
        message = "Choose exactly one of --gpu-type or --cpu-type, not both."
        raise typer.BadParameter(message)
    if gpu_type is not None:
        gpu_type_id, cpu_type_id = gpu_type.strip(), ""
    elif cpu_type is not None:
        gpu_type_id, cpu_type_id = "", cpu_type.strip()
    else:
        gpu_type_id = env.get("RUNPOD_GPU_TYPE", "").strip()
        cpu_type_id = env.get("RUNPOD_CPU_TYPE_ID", "").strip()
    if bool(gpu_type_id) == bool(cpu_type_id):
        message = "Configure exactly one of RUNPOD_GPU_TYPE or RUNPOD_CPU_TYPE_ID."
        raise typer.BadParameter(message)
    if not gpu_type_id and gpu_type is None:
        # A CPU selection should not inherit an unrelated GPU count from the environment.
        gpu_count = 1 if gpu_count is None else gpu_count
        if gpu_count != 1:
            message = "CPU submissions require a GPU count of 1."
            raise typer.BadParameter(message)
    elif gpu_count is None:
        gpu_count = _integer_setting(None, env, "RUNPOD_GPU_COUNT", default=1, minimum=1, label="GPU count")
    else:
        gpu_count = _integer_setting(gpu_count, env, "RUNPOD_GPU_COUNT", default=1, minimum=1, label="GPU count")
    volume_in_gb = _integer_setting(
        volume_in_gb, env, "RUNPOD_VOLUME_IN_GB", default=0, minimum=0, label="Persistent volume size"
    )
    if cpu_type_id and volume_in_gb > 0:
        message = "Runpod CPU Pods do not support a host-local persistent volume; set --volume-in-gb to 0."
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

    with tempfile.TemporaryDirectory(prefix="runpod-wheel-") as temp_dir:
        wheel_path = build_wheel(project_dir, Path(temp_dir))
        submission_options = SubmissionOptions(
            project_dir=project_dir.resolve(),
            wheel_path=wheel_path,
            image_ref=image_ref,
            template_id=template_id,
            gpu_type_id=gpu_type_id or None,
            cpu_type_id=cpu_type_id or None,
            gpu_count=gpu_count,
            volume_in_gb=volume_in_gb,
            command=tuple(command),
            output_dir=output_dir.resolve(),
            remote_output_dir=PurePosixPath(remote_output_dir),
            remote_staging_dir=PurePosixPath(remote_staging_dir),
            container_disk_gb=container_disk_gb,
            startup_timeout_seconds=startup_timeout,
        )
        typer.echo(
            f"Image: {submission_options.image_ref}\n"
            f"Compute: {submission_options.gpu_type_id or submission_options.cpu_type_id}\n"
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

"""Build-independent orchestration for one ephemeral Runpod Pod."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError, SubmissionTimeoutError

if TYPE_CHECKING:
    from runpod_cli.sdk import RunpodSDKManager
    from runpod_cli.ssh import RunpodSSHTransport

SHA256_HEX_LENGTH = 64
DEFAULT_REMOTE_STAGING_DIR = PurePosixPath("/runpod-cli-staging")


@dataclass(frozen=True, slots=True)
class SubmissionOptions:
    """Immutable configuration for one remote command."""

    project_dir: Path
    wheel_path: Path
    image_ref: str
    template_id: str
    command: tuple[str, ...]
    output_dir: Path
    remote_output_dir: PurePosixPath
    remote_staging_dir: PurePosixPath = DEFAULT_REMOTE_STAGING_DIR
    gpu_type_id: str | None = None
    cpu_type_id: str | None = None
    gpu_count: int = 1
    volume_in_gb: int = 0
    container_disk_gb: int = 50
    startup_timeout_seconds: float = 300
    poll_interval_seconds: float = 2


def is_digest_pinned(image_ref: str) -> bool:
    """Return whether an image reference ends in a complete SHA-256 digest."""
    if "@sha256:" not in image_ref:
        return False
    digest = image_ref.rsplit("@sha256:", maxsplit=1)[-1]
    return len(digest) == SHA256_HEX_LENGTH and all(char in "0123456789abcdef" for char in digest)


def _validate_options(options: SubmissionOptions) -> None:  # ruff: ignore[complex-structure, too-many-branches] - ordered validation checks.
    if not is_digest_pinned(options.image_ref):
        message = "Runpod image must be pinned by an @sha256: digest."
        raise SubmissionError(message)
    if not options.template_id.strip():
        message = "A Runpod template ID is required for private image access."
        raise SubmissionError(message)
    has_gpu = bool(options.gpu_type_id and options.gpu_type_id.strip())
    has_cpu = bool(options.cpu_type_id and options.cpu_type_id.strip())
    if has_gpu == has_cpu:
        message = "Exactly one of GPU type or CPU instance type must be provided."
        raise SubmissionError(message)
    if has_gpu and options.gpu_count < 1:
        message = "GPU count must be positive."
        raise SubmissionError(message)
    if has_cpu and options.gpu_count != 1:
        message = "GPU count can only be set for GPU submissions."
        raise SubmissionError(message)
    if has_cpu and options.volume_in_gb > 0:
        message = "Runpod CPU Pods do not support a host-local persistent volume; set volume size to 0."
        raise SubmissionError(message)
    if options.volume_in_gb < 0:
        message = "Persistent volume size cannot be negative."
        raise SubmissionError(message)
    if not options.command:
        message = "A command is required after '--'."
        raise SubmissionError(message)
    if not options.wheel_path.is_file():
        message = f"Built project wheel does not exist: {options.wheel_path}"
        raise SubmissionError(message)
    if options.container_disk_gb < 1:
        message = "Container disk size must be positive."
        raise SubmissionError(message)
    if options.startup_timeout_seconds <= 0 or options.poll_interval_seconds < 0:
        message = "Startup timeout must be positive and poll interval nonnegative."
        raise SubmissionError(message)
    for path in (options.remote_output_dir, options.remote_staging_dir):
        if not path.is_absolute() or path == PurePosixPath("/") or ".." in path.parts:
            message = "Remote output and staging directories must be absolute non-root paths without '..'."
            raise SubmissionError(message)


def _wait_until_running(
    pod_id: str,
    manager: RunpodSDKManager,
    transport: RunpodSSHTransport,
    *,
    timeout_seconds: float,
    poll_interval_seconds: float,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        pod = manager.get_pod(pod_id)
        state = "UNKNOWN" if pod is None else str(pod.get("desiredStatus", pod.get("status", "UNKNOWN")))
        if state == "RUNNING" and transport.is_ready(pod_id):
            return
        if state in {"EXITED", "TERMINATED", "FAILED"}:
            message = f"Runpod Pod {pod_id} entered terminal state {state}."
            raise SubmissionRuntimeError(message)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            message = f"Runpod Pod {pod_id} startup timed out after {timeout_seconds:g}s."
            raise SubmissionTimeoutError(message)
        time.sleep(min(poll_interval_seconds, remaining))


def submit(options: SubmissionOptions, *, manager: RunpodSDKManager, transport: RunpodSSHTransport) -> int:
    """Run a built wheel on a newly created Pod and always terminate it.

    Returns:
        The remote command's exit code.

    Raises:
        SubmissionRuntimeError: If Pod termination fails.
    """
    _validate_options(options)
    pod_id: str | None = None
    try:  # ruff: ignore[too-many-statements-in-try-clause] - all Pod operations require cleanup.
        pod_id = manager.create(options)
        _wait_until_running(
            pod_id,
            manager,
            transport,
            timeout_seconds=options.startup_timeout_seconds,
            poll_interval_seconds=options.poll_interval_seconds,
        )
        wheel_name = options.wheel_path.name
        remote_wheel = options.remote_staging_dir / "wheels" / wheel_name
        transport.upload(pod_id, options.wheel_path, remote_wheel)
        transport.install_wheel(pod_id, remote_wheel)
        transport.prepare_output(pod_id, options.remote_output_dir)
        exit_code = transport.run(pod_id, options.command)
        options.output_dir.mkdir(parents=True, exist_ok=True)
        transport.download_output(pod_id, options.remote_output_dir, options.output_dir)
    except BaseException as error:
        if pod_id is not None:
            try:
                manager.terminate(pod_id)
            except Exception as cleanup_error:  # ruff: ignore[blind-except] - preserve the original failure.
                error.add_note(f"Could not terminate Pod {pod_id}: {cleanup_error}. Delete it in the Runpod console.")
        raise
    try:
        manager.terminate(pod_id)
    except Exception as cleanup_error:
        message = f"Could not terminate Pod {pod_id}: {cleanup_error}. Delete it in the Runpod console."
        raise SubmissionRuntimeError(message) from cleanup_error
    return exit_code

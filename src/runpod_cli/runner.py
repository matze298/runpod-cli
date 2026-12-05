"""Build-independent orchestration for one ephemeral Runpod Pod."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from rich.console import Console

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError, SubmissionTimeoutError

if TYPE_CHECKING:
    from runpod_cli.sdk import RunpodSDKManager
    from runpod_cli.ssh import RunpodSSHTransport

SHA256_HEX_LENGTH = 64
SECONDS_PER_MINUTE = 60
DEFAULT_REMOTE_STAGING_DIR = PurePosixPath("/runpod-cli-staging")
DEFAULT_REMOTE_WORKDIR = PurePosixPath("/runpod-cli-project")
STARTUP_PROGRESS_INTERVAL_SECONDS = 15
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SubmissionOptions:
    """Immutable configuration for one remote bootstrap run."""

    project_dir: Path
    source_archive_path: Path
    bootstrap_script_path: Path
    image_ref: str
    template_id: str | None
    gpu_type_id: str
    output_dir: Path
    remote_output_dir: PurePosixPath
    remote_staging_dir: PurePosixPath = DEFAULT_REMOTE_STAGING_DIR
    remote_workdir: PurePosixPath = DEFAULT_REMOTE_WORKDIR
    container_disk_gb: int = 50
    startup_timeout_seconds: float | None = None
    poll_interval_seconds: float = 2


def is_digest_pinned(image_ref: str) -> bool:
    """Return whether an image reference ends in a complete SHA-256 digest."""
    if "@sha256:" not in image_ref:
        return False
    digest = image_ref.rsplit("@sha256:", maxsplit=1)[-1]
    return len(digest) == SHA256_HEX_LENGTH and all(char in "0123456789abcdef" for char in digest)


def _validate_options(options: SubmissionOptions) -> None:
    if not is_digest_pinned(options.image_ref):
        message = "Runpod image must be pinned by an @sha256: digest."
        raise SubmissionError(message)
    if not options.gpu_type_id.strip():
        message = "A Runpod GPU type ID is required."
        raise SubmissionError(message)
    for label, path in (
        ("Source archive", options.source_archive_path),
        ("Bootstrap script", options.bootstrap_script_path),
    ):
        if not path.is_file():
            message = f"{label} does not exist: {path}"
            raise SubmissionError(message)
    if options.container_disk_gb < 1:
        message = "Container disk size must be positive."
        raise SubmissionError(message)
    if (
        options.startup_timeout_seconds is not None and options.startup_timeout_seconds <= 0
    ) or options.poll_interval_seconds < 0:
        message = "Startup timeout must be positive when set and poll interval nonnegative."
        raise SubmissionError(message)
    for path in (options.remote_output_dir, options.remote_staging_dir, options.remote_workdir):
        if not path.is_absolute() or path == PurePosixPath("/") or ".." in path.parts:
            message = "Remote output and staging directories must be absolute non-root paths without '..'."
            raise SubmissionError(message)


def _wait_until_running(
    pod_id: str,
    manager: RunpodSDKManager,
    transport: RunpodSSHTransport,
    *,
    timeout_seconds: float | None,
    poll_interval_seconds: float,
) -> None:
    started_at = time.monotonic()
    next_progress_at = started_at + STARTUP_PROGRESS_INTERVAL_SECONDS
    while True:
        pod = manager.get_pod(pod_id)
        state = "UNKNOWN" if pod is None else str(pod.get("desiredStatus", pod.get("status", "UNKNOWN")))
        if state == "RUNNING" and transport.is_ready(pod_id):
            return
        if state in {"EXITED", "TERMINATED", "FAILED"}:
            message = f"Runpod Pod {pod_id} entered terminal state {state}."
            raise SubmissionRuntimeError(message)
        now = time.monotonic()
        if timeout_seconds is not None and now - started_at >= timeout_seconds:
            message = f"Runpod Pod {pod_id} startup timed out after {timeout_seconds:g}s."
            raise SubmissionTimeoutError(message)
        if now >= next_progress_at:
            elapsed_seconds = int(now - started_at)
            elapsed = (
                f"{elapsed_seconds // SECONDS_PER_MINUTE}m {elapsed_seconds % SECONDS_PER_MINUTE}s"
                if elapsed_seconds >= SECONDS_PER_MINUTE
                else f"{elapsed_seconds}s"
            )
            logger.info(
                "⏳ [yellow]Still waiting for Pod %s startup and SSH readiness; waited %s.[/yellow]",
                pod_id,
                elapsed,
            )
            next_progress_at = now + STARTUP_PROGRESS_INTERVAL_SECONDS
        sleep_seconds = poll_interval_seconds
        if timeout_seconds is not None:
            remaining = timeout_seconds - (now - started_at)
            sleep_seconds = min(sleep_seconds, max(0, remaining))
        time.sleep(sleep_seconds)


def _stop_for_inspection(pod_id: str, manager: RunpodSDKManager) -> None:
    manager.stop(pod_id)
    logger.info("🛑 [bold yellow]Stopped Pod %s[/bold yellow]; it remains available for log inspection.", pod_id)
    logger.warning(
        "⚠️ [bold yellow]Persistent volume storage, if attached, may continue to incur charges "
        "while Pod %s is stopped.[/bold yellow]",
        pod_id,
    )


def submit(options: SubmissionOptions, *, manager: RunpodSDKManager, transport: RunpodSSHTransport) -> int:
    """Run a source project on a new Pod, download outputs, and stop the Pod.

    Returns:
        The bootstrap script's exit code.

    Raises:
        SubmissionRuntimeError: If stopping the Pod fails.
    """
    _validate_options(options)
    pod_id: str | None = None
    try:  # ruff: ignore[too-many-statements-in-try-clause] - all Pod operations require cleanup.
        pod_id = manager.create(options)
        logger.info("🚀 [bold cyan]Submitted Pod %s[/bold cyan]; waiting for startup and SSH readiness.", pod_id)
        if logger.isEnabledFor(logging.INFO):
            pod_url = f"https://console.runpod.io/pods?id={pod_id}"
            Console(stderr=True).print(f"🔗 [bold blue]Runpod console[/bold blue]: [link={pod_url}]{pod_url}[/link]")
        _wait_until_running(
            pod_id,
            manager,
            transport,
            timeout_seconds=options.startup_timeout_seconds,
            poll_interval_seconds=options.poll_interval_seconds,
        )
        logger.info("✅ [bold green]Pod %s is running and SSH is ready[/bold green]; preparing the project.", pod_id)
        remote_archive = options.remote_staging_dir / "project.tar.gz"
        remote_bootstrap = options.remote_staging_dir / "bootstrap.sh"
        transport.upload(pod_id, options.source_archive_path, remote_archive)
        transport.upload(pod_id, options.bootstrap_script_path, remote_bootstrap)
        transport.prepare_project(pod_id, remote_archive, options.remote_workdir)
        transport.prepare_output(pod_id, options.remote_output_dir)
        options.output_dir.mkdir(parents=True, exist_ok=True)
        output_dir = options.output_dir.resolve()
        output_name = output_dir.name or "runpod-output"
        log_root = output_dir.parent / f"{output_name}-logs"
        log_dir = log_root / pod_id
        exit_code = transport.run_with_logs(pod_id, ("sh", str(remote_bootstrap)), log_dir)
        transport.download_output(pod_id, options.remote_output_dir, options.output_dir)
    except BaseException as error:
        if pod_id is not None:
            try:
                _stop_for_inspection(pod_id, manager)
            except Exception as cleanup_error:
                cleanup_message = (
                    f"Could not stop Pod {pod_id}: {cleanup_error}. Stop it in the Runpod console; "
                    "it may continue to incur compute or storage charges."
                )
                logger.exception(cleanup_message)
                error.add_note(cleanup_message)
        raise
    try:
        _stop_for_inspection(pod_id, manager)
    except Exception as cleanup_error:
        message = f"Could not stop Pod {pod_id}: {cleanup_error}. Stop it in the Runpod console."
        raise SubmissionRuntimeError(message) from cleanup_error
    return exit_code

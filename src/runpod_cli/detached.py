"""Detached Runpod Pod submission and retrieval commands."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import tarfile
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, TYPE_CHECKING, Annotated

import httpx
import typer
from rich.console import Console
from rich.table import Table

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError
from runpod_cli.read_api import RunpodReadAPI
from runpod_cli.runner import is_digest_pinned
from runpod_cli.source import build_source_archive
from runpod_cli.storage import RunStorage

if TYPE_CHECKING:
    from collections.abc import Mapping


app = typer.Typer(help="List and retrieve detached runs.")
UPLOAD_GRACE_SECONDS = 1800
MAX_PRESIGN_SECONDS = 604800
MAX_SINGLE_UPLOAD_BYTES = 5 * 1024**3 - 5 * 1024**2


@dataclass(frozen=True, slots=True)
class PodCreateOptions:
    """Fields required to create a detached Pod."""

    api_key: str
    name: str
    image: str
    gpu_type: str
    disk_gb: int
    args: str
    stop_at: datetime


@dataclass(frozen=True, slots=True)
class DetachedSubmissionOptions:
    """Local inputs and runtime bounds for one detached submission."""

    api_key: str
    source_archive: Path
    bootstrap_script: Path
    image: str
    gpu_type: str
    disk_gb: int
    max_runtime_seconds: int


@dataclass(frozen=True, slots=True)
class CliSubmissionOptions:
    """Validated inputs selected by the `submit` command."""

    project_dir: Path
    bootstrap_script: Path
    api_key: str
    image: str
    gpu_type: str
    max_runtime_seconds: int
    watch: bool


_POD_RUNNER = """
import base64
import datetime
import hashlib
import http.client
import io
import json
import os
import selectors
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit
config = json.loads(base64.b64decode(sys.argv[1]))

def unpack(path, destination):
    os.makedirs(destination, exist_ok=True)
    root = os.path.realpath(destination)
    with tarfile.open(path, mode="r:gz") as bundle:
        for item in bundle.getmembers():
            target = os.path.realpath(os.path.join(root, item.name))
            if target != root and not target.startswith(root + os.sep): raise ValueError("unsafe archive path")
            if item.issym() or item.islnk(): raise ValueError("archive links are not accepted")
        bundle.extractall(destination)

def digest(path):
    value = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""): value.update(chunk)
    return {"size": os.path.getsize(path), "sha256": value.hexdigest()}

def put_file(url, path):
    failure = None
    for delay in (0, 5, 15):
        if delay: time.sleep(delay)
        try:
            target = urlsplit(url)
            connection = http.client.HTTPSConnection(target.netloc, timeout=300)
            connection.putrequest("PUT", target.path + "?" + target.query)
            connection.putheader("Content-Length", str(os.path.getsize(path)))
            connection.putheader("Content-Type", "application/octet-stream")
            connection.endheaders()
            with open(path, "rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""): connection.send(chunk)
            response = connection.getresponse()
            if response.status < 300:
                connection.close()
                return
            failure = RuntimeError("result upload failed with HTTP " + str(response.status))
            connection.close()
        except OSError as error:
            failure = error
    raise RuntimeError("result upload failed after retries") from failure

with tempfile.TemporaryDirectory(prefix="runpod-cli-") as temp:
    input_path = os.path.join(temp, "input.tar.gz")
    with urllib.request.urlopen(config["input_url"], timeout=300) as response, open(input_path, "wb") as target:
        while chunk := response.read(1024 * 1024): target.write(chunk)
    unpack(input_path, temp)
    project = os.path.join(temp, "project")
    unpack(os.path.join(temp, "project.tar.gz"), project)
    output = "/runpod-outputs"
    os.makedirs(output, exist_ok=True)
    stdout_path, stderr_path = os.path.join(temp, "stdout.log"), os.path.join(temp, "stderr.log")
    with open(stdout_path, "wb") as stdout, open(stderr_path, "wb") as stderr:
        command = ["sh", os.path.join(temp, "bootstrap.sh")]
        process = subprocess.Popen(
            command,
            cwd=project,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ, (stdout, sys.stdout.buffer))
        selector.register(process.stderr, selectors.EVENT_READ, (stderr, sys.stderr.buffer))
        deadline = time.monotonic() + config["max_runtime_seconds"]
        terminated_at = None
        timed_out = False
        while selector.get_map():
            for key, _ in selector.select(timeout=1):
                chunk = os.read(key.fileobj.fileno(), 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                target, terminal = key.data
                target.write(chunk); target.flush(); terminal.write(chunk); terminal.flush()
            if process.poll() is None and not timed_out and time.monotonic() >= deadline:
                timed_out = True; terminated_at = time.monotonic()
                os.killpg(process.pid, signal.SIGTERM)
            elif process.poll() is None and timed_out and time.monotonic() - terminated_at >= 30:
                os.killpg(process.pid, signal.SIGKILL)
        code = process.wait()
    paths = [stdout_path, stderr_path]
    for folder, _, names in os.walk(output): paths.extend(os.path.join(folder, name) for name in names)
    files = {os.path.relpath(path, temp): digest(path) for path in paths}
    result = os.path.join(temp, "result.tar.gz")
    manifest = {
        "run_id": config["run_id"],
        "exit_code": code,
        "timed_out": timed_out,
        "finished_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "files": files,
    }
    with tarfile.open(result, "w:gz") as archive:
        archive.add(stdout_path, arcname="stdout.log"); archive.add(stderr_path, arcname="stderr.log")
        archive.add(output, arcname="outputs")
        data = json.dumps(manifest, sort_keys=True).encode()
        info = tarfile.TarInfo("manifest.json"); info.size = len(data); archive.addfile(info, io.BytesIO(data))
    if os.path.getsize(result) > 5 * 1024**3 - 5 * 1024**2:
        raise RuntimeError("result archive exceeds the supported 4.995 GiB single-upload limit")
    put_file(config["result_url"], result)
sys.exit(code)
"""


def _package_inputs(source_archive: Path, bootstrap_script: Path) -> bytes:
    """Build the exact files the Pod needs from local project preparation.

    Returns:
        A gzip archive containing project source and the selected bootstrap.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.add(source_archive, arcname="project.tar.gz")
        archive.add(bootstrap_script, arcname="bootstrap.sh")
    return buffer.getvalue()


def _runner_args(config: Mapping[str, object]) -> str:
    """Encode runner configuration into a shell-safe Python command.

    Returns:
        A command string that does not expose raw presigned URLs to shell parsing.
    """
    encoded = base64.b64encode(json.dumps(config, separators=(",", ":")).encode()).decode()
    code = base64.b64encode(_POD_RUNNER.encode()).decode()
    return f"python -c \"exec(__import__('base64').b64decode('{code}'))\" {encoded}"


def create_detached_pod(client: httpx.Client, options: PodCreateOptions) -> str:
    """Create a Pod with native exit and deadline lifecycle controls.

    Returns:
        The created or reconciled Pod ID.

    Raises:
        SubmissionRuntimeError: Runpod rejected the request or the Pod ID is ambiguous.
    """
    body = {
        "name": options.name,
        "image": options.image,
        "gpu": {"id": options.gpu_type, "count": 1},
        "disk": options.disk_gb,
        "args": options.args,
        "startSsh": False,
        "restarts": {"policy": "NEVER", "terminateOnExit": True},
        "stopAt": options.stop_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    }
    try:
        response = client.post(
            "https://api.runpod.io/v2/pods",
            headers={"Authorization": f"Bearer {options.api_key}"},
            json=body,
        )
        response.raise_for_status()
        payload: object = response.json()
    except (httpx.HTTPError, ValueError) as error:
        try:
            matches = [
                record
                for record in RunpodReadAPI(client, options.api_key).list_pods()
                if record.get("name") == options.name
            ]
        except SubmissionRuntimeError:
            matches = []
        if len(matches) == 1:
            return str(matches[0]["id"])
        message = f"Could not confirm detached Pod {options.name}; inspect Runpod by this exact name before retrying."
        raise SubmissionRuntimeError(message) from error
    if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
        message = f"Runpod created Pod {options.name} without returning its ID; inspect Runpod before retrying."
        raise SubmissionRuntimeError(message)
    return str(payload["id"])


def submit_detached(
    storage: RunStorage, api_client: httpx.Client, options: DetachedSubmissionOptions
) -> tuple[str, str]:
    """Upload a run bundle and create its bounded Pod.

    Returns:
        The new UUID run ID and the bound Runpod Pod ID.

    Raises:
        SubmissionError: Runtime exceeds the presigned URL limit.
    """
    if options.max_runtime_seconds <= 0 or options.max_runtime_seconds + UPLOAD_GRACE_SECONDS > MAX_PRESIGN_SECONDS:
        message = "--max-runtime must be positive and no longer than 6 days 23 hours."
        raise SubmissionError(message)
    run_id = str(uuid.uuid4())
    prefix = storage.run_prefix(run_id)
    input_key = f"{prefix}input.tar.gz"
    result_key = f"{prefix}result.tar.gz"
    lifetime = options.max_runtime_seconds + UPLOAD_GRACE_SECONDS
    record = {
        "run_id": run_id,
        "pod_id": None,
        "pod_name": f"runpod-cli-{run_id}",
        "created_at": datetime.now(UTC).isoformat(),
        "max_runtime_seconds": options.max_runtime_seconds,
        "image": options.image,
        "gpu_type": options.gpu_type,
    }
    storage.put(f"{prefix}request.json", json.dumps(record, sort_keys=True).encode(), content_type="application/json")
    input_bundle = _package_inputs(options.source_archive, options.bootstrap_script)
    if len(input_bundle) > MAX_SINGLE_UPLOAD_BYTES:
        message = "Input bundle exceeds R2's 4.995 GiB single-upload limit."
        raise SubmissionError(message)
    storage.put(input_key, input_bundle, content_type="application/gzip")
    input_url = storage.presign(input_key, operation="get_object", expires_seconds=lifetime)
    result_url = storage.presign(result_key, operation="put_object", expires_seconds=lifetime)
    config = {
        "run_id": run_id,
        "input_url": input_url,
        "result_url": result_url,
        "max_runtime_seconds": options.max_runtime_seconds,
    }
    pod_name = f"runpod-cli-{run_id}"
    now = datetime.now(UTC)
    pod_id = create_detached_pod(
        api_client,
        PodCreateOptions(
            api_key=options.api_key,
            name=pod_name,
            image=options.image,
            gpu_type=options.gpu_type,
            disk_gb=options.disk_gb,
            args=_runner_args(config),
            stop_at=now + timedelta(seconds=lifetime),
        ),
    )
    record["pod_id"] = pod_id
    record["created_at"] = now.isoformat()
    storage.put(f"{prefix}request.json", json.dumps(record, sort_keys=True).encode(), content_type="application/json")
    return run_id, pod_id


def _runtime_seconds(value: str) -> int:
    """Parse a positive Go-style duration suffix used for common CLI bounds.

    Returns:
        The parsed duration in seconds.

    Raises:
        BadParameter: The duration is malformed or nonpositive.
    """
    units = {"h": 3600, "m": 60, "s": 1}
    try:
        amount = int(value[:-1])
        seconds = amount * units[value[-1]]
    except (ValueError, KeyError, IndexError) as error:
        message = "Use --max-runtime as a positive whole number of hours, minutes, or seconds (for example 6h)."
        raise typer.BadParameter(message) from error
    if seconds <= 0:
        message = "--max-runtime must be positive."
        raise typer.BadParameter(message)
    return seconds


# ruff: ignore[too-many-parameters, too-many-positional-parameters, boolean-positional-parameter-default] - CLI wrapper.
def submit_command(
    context: typer.Context,
    project_dir: Annotated[Path, typer.Option(file_okay=False, help="Project directory to package.")] = Path(),
    image: Annotated[str | None, typer.Option(help="Digest-pinned container image.")] = None,
    gpu_type: Annotated[str | None, typer.Option(help="Runpod GPU type ID.")] = None,
    max_runtime: Annotated[str, typer.Option(help="Maximum workload runtime, for example 6h.")] = "6h",
    watch: Annotated[bool, typer.Option("--watch", help="Stream live Pod logs until completion or Ctrl+C.")] = False,
) -> None:
    """Submit a detached run and optionally watch its live Pod log stream.

    Raises:
        BadParameter: Local inputs or configuration are invalid.
        Exit: Remote submission failed.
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
    seconds = _runtime_seconds(max_runtime)
    storage = RunStorage.from_environment(dict(env))
    try:
        _submit_and_watch(
            storage,
            CliSubmissionOptions(
                project_dir=project_dir.resolve(),
                bootstrap_script=bootstrap.resolve(),
                api_key=api_key,
                image=image_ref,
                gpu_type=gpu,
                max_runtime_seconds=seconds,
                watch=watch,
            ),
        )
    except KeyboardInterrupt:
        typer.echo("Stopped watching locally; the Runpod Pod continues.")
    except (SubmissionError, SubmissionRuntimeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


def _submit_and_watch(storage: RunStorage, options: CliSubmissionOptions) -> None:
    """Create the source bundle, submit the run, and optionally stream logs."""
    with tempfile.TemporaryDirectory(prefix="runpod-detached-") as temp_dir:
        archive = build_source_archive(options.project_dir, Path(temp_dir) / "source.tar.gz")
        with httpx.Client(timeout=30.0) as client:
            run_id, pod_id = submit_detached(
                storage,
                client,
                DetachedSubmissionOptions(
                    api_key=options.api_key,
                    source_archive=archive,
                    bootstrap_script=options.bootstrap_script,
                    image=options.image,
                    gpu_type=options.gpu_type,
                    disk_gb=50,
                    max_runtime_seconds=options.max_runtime_seconds,
                ),
            )
            pod_url = f"https://console.runpod.io/pods?id={pod_id}"
            typer.echo(f"Submitted detached run {run_id} (Pod {pod_id})")
            Console().print(f"Runpod console: [link={pod_url}]{pod_url}[/link]")
            if options.watch:
                _stream_pod_logs(client, options.api_key, pod_id)


def _read_request(storage: RunStorage, run_id: str) -> dict[str, object]:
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
    if not isinstance(record, dict) or not isinstance(record.get("run_id"), str):
        message = "Run request record is invalid."
        raise SubmissionRuntimeError(message)
    if not all(isinstance(key, str) for key in record):
        message = "Run request record is invalid."
        raise SubmissionRuntimeError(message)
    return {key: value for key, value in record.items() if isinstance(key, str)}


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


def _stream_pod_logs(client: httpx.Client, api_key: str, pod_id: str) -> None:
    """Print live Pod stdout and stderr until the stream ends."""
    for event in RunpodReadAPI(client, api_key).stream_logs(pod_id):
        stream = Console(stderr=event.get("source") == "stderr").file
        stream.write(str(event.get("line", "")) + "\n")
        stream.flush()


@app.command()
def watch(run_id: str) -> None:
    """Watch a detached run's Pod logs; Ctrl+C leaves the workload running.

    Raises:
        BadParameter: Required Runpod credentials are missing.
        Exit: The run record or Runpod API request is invalid.
    """
    storage = RunStorage.from_environment()
    api_key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not api_key:
        message = "Set RUNPOD_API_KEY with pods:read scope to stream this run."
        raise typer.BadParameter(message)
    try:
        pod_id = _require_pod_id(_read_request(storage, run_id))
        with httpx.Client(timeout=30.0) as client:
            _stream_pod_logs(client, api_key, pod_id)
    except KeyboardInterrupt:
        typer.echo("Stopped watching locally; the Runpod Pod continues.")
    except SubmissionRuntimeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command("list")
def list_runs() -> None:
    """List detached runs stored in R2."""
    storage = RunStorage.from_environment()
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
        Exit: The Runpod API request failed.
    """
    storage = RunStorage.from_environment()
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
    try:
        with httpx.Client(timeout=20.0) as client:
            pod = RunpodReadAPI(client, api_key).get(f"pods/{pod_id}", scope="pods:read")
    except SubmissionRuntimeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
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
    """Verify and download a result archive.

    Raises:
        Exit: The archive is invalid or remote storage failed.
    """
    storage = RunStorage.from_environment()
    try:
        target = _download_run(storage, run_id, output_dir, delete=delete)
    except (SubmissionError, SubmissionRuntimeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(f"Downloaded {run_id} to {target}")
    if delete:
        typer.echo("Deleted the remote run objects.")


def _download_run(storage: RunStorage, run_id: str, output_dir: Path, *, delete: bool) -> Path:
    """Stream, verify and publish one run, then optionally delete its cloud objects.

    Returns:
        The local run directory.
    """
    target = output_dir.resolve() / run_id
    with tempfile.TemporaryDirectory(prefix="runpod-download-") as temp_dir:
        archive_path = Path(temp_dir) / "result.tar.gz"
        storage.download_to(f"{storage.run_prefix(run_id)}result.tar.gz", archive_path)
        extract_verified_result(archive_path, run_id, target)
        if delete:
            storage.delete_run(run_id)
    return target


def extract_verified_result(archive_data: bytes | Path, run_id: str, target: Path) -> None:
    """Validate the result manifest, file paths and digests before publishing locally.

    Raises:
        SubmissionError: Archive paths, run ID, manifest or checksums are invalid.
    """
    if target.exists():
        message = f"Destination already exists: {target}"
        raise SubmissionError(message)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{run_id}-", dir=target.parent) as temp:
        staging = Path(temp) / "run"
        staging.mkdir()
        _extract_and_verify(archive_data, run_id, staging)
        staging.replace(target)


def _extract_and_verify(archive_data: bytes | Path, run_id: str, staging: Path) -> None:
    """Stream safe archive files to staging and validate the run manifest.

    Raises:
        SubmissionError: Archive structure, manifest, or file digests are invalid.
    """
    try:
        file_records, manifest_data = _scan_result_archive(archive_data, staging)
    except (tarfile.TarError, OSError) as error:
        message = "Result archive is corrupt."
        raise SubmissionError(message) from error
    manifest_data = _verify_result_manifest(file_records, manifest_data, run_id)
    (staging / "manifest.json").write_bytes(manifest_data)


def _scan_result_archive(
    archive_data: bytes | Path, staging: Path
) -> tuple[dict[str, dict[str, object]], bytes | None]:
    """Open a local archive and stream its members to the staging directory.

    Returns:
        File digests and the manifest bytes, if present.
    """
    if isinstance(archive_data, bytes):
        with tarfile.open(fileobj=io.BytesIO(archive_data), mode="r:gz") as archive:
            return _scan_archive_members(archive, staging)
    with tarfile.open(name=str(archive_data), mode="r:gz") as archive:
        return _scan_archive_members(archive, staging)


def _scan_archive_members(archive: tarfile.TarFile, staging: Path) -> tuple[dict[str, dict[str, object]], bytes | None]:
    """Stream safe archive members to staging and return their manifest data.

    Returns:
        File digests and the manifest bytes, if present.

    Raises:
        SubmissionError: A member path, type, or name is unsafe.
    """
    file_records: dict[str, dict[str, object]] = {}
    manifest_data: bytes | None = None
    for member in archive:
        path = Path(member.name)
        if path.is_absolute() or ".." in path.parts or member.issym() or member.islnk():
            message = "Result archive contains an unsafe path or link."
            raise SubmissionError(message)
        if member.isdir():
            continue
        if not member.isfile():
            message = "Result archive contains an unsupported file type."
            raise SubmissionError(message)
        source = archive.extractfile(member)
        if source is None:
            message = "Result archive contains an unreadable file."
            raise SubmissionError(message)
        with source:
            if member.name == "manifest.json":
                if manifest_data is not None:
                    message = "Result archive contains duplicate manifests."
                    raise SubmissionError(message)
                manifest_data = source.read(1024 * 1024 + 1)
                continue
            if member.name in file_records:
                message = "Result archive contains a duplicate file."
                raise SubmissionError(message)
            file_records[member.name] = _write_archive_file(member.name, source, staging)
    return file_records, manifest_data


def _verify_result_manifest(
    file_records: dict[str, dict[str, object]], manifest_data: bytes | None, run_id: str
) -> bytes:
    """Check the run ID and file digests from the archive manifest.

    Returns:
        The valid manifest bytes.

    Raises:
        SubmissionError: The manifest is absent, invalid, or mismatched.
    """
    if manifest_data is None or len(manifest_data) > 1024 * 1024:
        message = "Result archive has no valid manifest."
        raise SubmissionError(message)
    try:
        manifest: object = json.loads(manifest_data)
    except json.JSONDecodeError as error:
        message = "Result archive has no valid manifest."
        raise SubmissionError(message) from error
    if not isinstance(manifest, dict) or manifest.get("run_id") != run_id or manifest.get("files") != file_records:
        message = "Result manifest does not match the requested run or file checksums."
        raise SubmissionError(message)
    return manifest_data


def _write_archive_file(name: str, source: IO[bytes], staging: Path) -> dict[str, object]:
    """Write and hash one validated regular tar member.

    Returns:
        The file size and SHA-256 digest.

    """
    destination = staging / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    checksum = hashlib.sha256()
    size = 0
    with destination.open("wb") as output:
        while chunk := source.read(1024 * 1024):
            output.write(chunk)
            checksum.update(chunk)
            size += len(chunk)
    return {"size": size, "sha256": checksum.hexdigest()}


@app.command()
def delete(
    run_id: str,
    *,
    yes: Annotated[bool, typer.Option("--yes", help="Skip the confirmation prompt.")] = False,
) -> None:
    """Delete one run's exact object prefix.

    Raises:
        Abort: The confirmation was declined.
        Exit: Remote storage failed.
    """
    storage = RunStorage.from_environment()
    if not yes and not typer.confirm(f"Delete all cloud objects for run {run_id}?"):
        raise typer.Abort
    try:
        removed = storage.delete_run(run_id)
    except (SubmissionError, SubmissionRuntimeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(f"Deleted {removed} object(s) for {run_id}.")

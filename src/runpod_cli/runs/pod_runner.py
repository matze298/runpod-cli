"""Standalone workload runner executed inside the Runpod Pod."""

from __future__ import annotations

import base64
import datetime as dt
import http.client
import json
import os
import selectors
import shutil
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - the runner must execute the user's bootstrap.
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import IO, cast
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from runpod_cli.storage.archive import MAX_SINGLE_UPLOAD_BYTES, extract_archive_safely, write_result_archive

TERMINATION_GRACE_SECONDS = 30
UPLOAD_TIMEOUT_SECONDS = 300
SELECT_TIMEOUT_SECONDS = 1
CHUNK_SIZE = 1024 * 1024
HTTP_SUCCESS_LIMIT = 300
DATASET_WORKERS = 4


def put_file(url: str, path: Path) -> None:
    """Upload the result to the object-scoped presigned URL with short retries.

    This runner has no third-party packages: Runpod images only promise Python
    and a shell, so keep retry policy in this standard-library module.

    Raises:
        RuntimeError: All upload attempts failed.
    """
    failure: OSError | RuntimeError | None = None
    for attempt in range(3):
        if attempt:
            time.sleep(5 * attempt)
        target = urlsplit(url)
        connection = http.client.HTTPSConnection(target.netloc, timeout=UPLOAD_TIMEOUT_SECONDS)
        try:  # ruff: ignore[too-many-statements-in-try-clause] - one HTTP attempt owns setup, streaming, and response validation.
            connection.putrequest("PUT", target.path + "?" + target.query)
            connection.putheader("Content-Length", str(path.stat().st_size))
            connection.putheader("Content-Type", "application/octet-stream")
            connection.endheaders()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
                    connection.send(chunk)
            response = connection.getresponse()
            if response.status >= HTTP_SUCCESS_LIMIT:
                failure = RuntimeError(f"result upload failed with HTTP {response.status}")
                continue
        except OSError as error:
            failure = error
        else:
            return
        finally:
            connection.close()
    msg = "result upload failed after three attempts"
    raise RuntimeError(msg) from failure


def run_bootstrap(  # ruff: ignore[too-many-parameters, too-many-positional-parameters] - streams and enforces the process lifetime.
    project: Path,
    bootstrap: Path,
    stdout_path: Path,
    stderr_path: Path,
    max_runtime_seconds: int,
    environment: dict[str, str] | None = None,
) -> tuple[int, bool]:
    """Run the bootstrap, forward both streams, and enforce its runtime limit.

    Returns:
        The bootstrap exit code and whether the runtime limit was reached.

    Raises:
        RuntimeError: Bootstrap output streams could not be captured.
    """
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - runs the user-provided bootstrap inside their Pod.
            ["/bin/sh", str(bootstrap)],
            cwd=project,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        # Keep the pipes open concurrently so large writes to either stream cannot block.
        process_stdout = process.stdout
        process_stderr = process.stderr
        if process_stdout is None or process_stderr is None:
            msg = "could not capture bootstrap output"
            raise RuntimeError(msg)
        # Forward live output while retaining complete copies for the result archive.
        with selectors.DefaultSelector() as selector:
            selector.register(process_stdout, selectors.EVENT_READ, (stdout, sys.stdout.buffer))
            selector.register(process_stderr, selectors.EVENT_READ, (stderr, sys.stderr.buffer))
            deadline = time.monotonic() + max_runtime_seconds
            terminated_at: float | None = None
            timed_out = False
            while process.poll() is None or selector.get_map():
                for key, _ in selector.select(timeout=SELECT_TIMEOUT_SECONDS):
                    fileobj = cast("IO[bytes]", key.fileobj)
                    chunk = os.read(fileobj.fileno(), 65536)
                    if not chunk:
                        selector.unregister(fileobj)
                        continue
                    target, terminal = key.data
                    target.write(chunk)
                    target.flush()
                    terminal.write(chunk)
                    terminal.flush()
                now = time.monotonic()
                # Runpod's stopAt is the hard fallback. This earlier timeout gives
                # the runner time to stop child processes and upload a result archive.
                if not timed_out and now >= deadline:
                    timed_out = True
                    terminated_at = now
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGTERM)
                elif timed_out and terminated_at is not None and now - terminated_at >= TERMINATION_GRACE_SECONDS:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
        return process.wait(), timed_out


def _dataset_target(root: Path, relative_path: object) -> Path:
    """Resolve one manifest path beneath the staging root.

    Returns:
        A path contained by the staging root.

    Raises:
        TypeError: The manifest path is not a string or contains a backslash.
        ValueError: The manifest path is invalid or escapes the staging root.
    """
    if not isinstance(relative_path, str) or not relative_path or "\\" in relative_path:
        msg = "dataset manifest contains an invalid relative path"
        raise TypeError(msg)
    relative = Path(relative_path)
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or "." in relative.parts
        or "//" in relative_path
        or relative_path.startswith("/")
    ):
        msg = "dataset manifest contains an unsafe relative path"
        raise ValueError(msg)
    target = root.joinpath(relative)
    if not target.resolve().is_relative_to(root.resolve()):
        msg = "dataset manifest path escapes staging directory"
        raise ValueError(msg)
    return target


def _download_dataset_object(item: object, destination: Path, timeout: int) -> int:
    if not isinstance(item, dict):
        msg = "dataset manifest contains an invalid object"
        raise TypeError(msg)
    url, size, etag = item.get("url"), item.get("size"), item.get("etag")
    if not isinstance(url, str) or urlsplit(url).scheme != "https" or type(size) is not int or size < 0:
        msg = "dataset manifest contains invalid transfer metadata"
        raise TypeError(msg)
    if not isinstance(etag, str):
        msg = "dataset manifest contains invalid transfer metadata"
        raise TypeError(msg)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".partial")
    request = Request(url, headers={"If-Match": etag})  # ruff: ignore[suspicious-url-open-usage] - URL was validated as HTTPS.
    received = 0
    try:  # ruff: ignore[too-many-statements-in-try-clause] - one streamed transfer owns cleanup and size validation.
        with urlopen(request, timeout=timeout) as response, temporary.open("wb") as stream:  # ruff: ignore[suspicious-url-open-usage] - URL scheme is checked as HTTPS above.
            if response.status >= HTTP_SUCCESS_LIMIT:
                msg = f"dataset download failed with HTTP {response.status}"
                raise RuntimeError(msg)  # ruff: ignore[raise-within-try] - abort this streamed response and remove its partial file.
            while chunk := response.read(CHUNK_SIZE):
                stream.write(chunk)
                received += len(chunk)
        if received != size:
            msg = "dataset download size did not match its manifest"
            raise RuntimeError(msg)  # ruff: ignore[raise-within-try] - reject partial data before publishing the file.
        Path(temporary).replace(destination)
    except Exception:
        with suppress(OSError):
            temporary.unlink()
        raise
    return received


def stage_dataset(manifest_url: str, destination: Path, timeout: int) -> Path:
    """Download a fixed, verified object manifest to a local directory.

    Returns:
        The directory containing the complete dataset.

    Raises:
        ValueError: The manifest is invalid or does not fit available disk space.
    """
    if urlsplit(manifest_url).scheme != "https":
        msg = "dataset manifest URL must use HTTPS"
        raise ValueError(msg)
    with urlopen(manifest_url, timeout=min(30, timeout)) as response:  # ruff: ignore[suspicious-url-open-usage] - caller validates a presigned HTTPS URL.
        manifest: object = json.loads(response.read())
    if not isinstance(manifest, list) or not manifest:
        msg = "dataset manifest is empty or invalid"
        raise ValueError(msg)
    targets = [_dataset_target(destination, item.get("path") if isinstance(item, dict) else None) for item in manifest]
    if len(set(targets)) != len(targets):
        msg = "dataset manifest contains conflicting paths"
        raise ValueError(msg)
    for target in targets:
        if any(other != target and other.is_relative_to(target) for other in targets):
            msg = "dataset manifest contains conflicting paths"
            raise ValueError(msg)
    expected = sum(item.get("size", -1) for item in manifest if isinstance(item, dict))
    destination.parent.mkdir(parents=True, exist_ok=True)
    if expected < 0 or shutil.disk_usage(destination.parent).free < expected:
        msg = "dataset does not fit available container disk space"
        raise ValueError(msg)
    destination.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=DATASET_WORKERS) as executor:
        list(
            executor.map(
                lambda pair: _download_dataset_object(pair[0], pair[1], min(300, timeout)),
                zip(manifest, targets, strict=True),
            )
        )
    return destination


def run(config: dict[str, object], input_bundle: Path) -> int:  # ruff: ignore[too-many-locals] - the runner owns one complete temporary lifecycle.
    """Run the project bootstrap, capture logs, and upload outputs.

    Returns:
        The bootstrap exit code.

    Raises:
        TypeError: The launch configuration has an invalid runtime value.
        TimeoutError: Dataset staging consumes the configured runtime.
        RuntimeError: The result archive is too large or upload fails.
    """
    with tempfile.TemporaryDirectory(prefix="runpod-cli-") as temp_name:
        root = Path(temp_name)
        # The input tar contains only the source tar, bootstrap, and runner files.
        extract_archive_safely(input_bundle, root)
        project = root / "project"
        extract_archive_safely(root / "project.tar.gz", project)
        output = Path("/runpod-outputs")
        output.mkdir(parents=True, exist_ok=True)
        stdout_path, stderr_path = root / "stdout.log", root / "stderr.log"
        runtime = config.get("max_runtime_seconds")
        if not isinstance(runtime, int):
            msg = "invalid runtime in launch configuration"
            raise TypeError(msg)
        environment = os.environ.copy()
        if config.get("has_experiment_config") is True:
            environment["RUNPOD_EXPERIMENT_CONFIG"] = str(root / "experiment.yaml")
        dataset_manifest_url = config.get("dataset_manifest_url")
        if isinstance(dataset_manifest_url, str):
            dataset_path = Path("/runpod-datasets") / str(config["run_id"])
            started_at = time.monotonic()
            try:
                environment["RUNPOD_DATASET_PATH"] = str(stage_dataset(dataset_manifest_url, dataset_path, runtime))
                remaining = runtime - int(time.monotonic() - started_at)
                if remaining <= 0:
                    msg_0 = "dataset staging exceeded the workload runtime"
                    raise TimeoutError(msg_0)
            except (OSError, RuntimeError, TypeError, ValueError) as error:
                with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
                    del stdout
                    stderr.write(f"Dataset staging failed: {type(error).__name__}.\n".encode())
                code, timed_out = 1, False
            else:
                code, timed_out = run_bootstrap(
                    project, root / "bootstrap.sh", stdout_path, stderr_path, remaining, environment
                )
        else:
            code, timed_out = run_bootstrap(
                project, root / "bootstrap.sh", stdout_path, stderr_path, runtime, environment
            )
        # Keep the manifest small; logs and workload files are the useful payload.
        manifest = {
            "run_id": config["run_id"],
            "exit_code": code,
            "timed_out": timed_out,
            "finished_at": dt.datetime.now(dt.UTC).isoformat(),
        }
        for key in ("experiment_name", "experiment_config_sha256", "dataset"):
            if key in config:
                manifest[key] = config[key]
        result = write_result_archive(root, output, manifest)
        if result.stat().st_size > MAX_SINGLE_UPLOAD_BYTES:
            msg = "result archive exceeds R2's 4.995 GiB single-upload limit"
            raise RuntimeError(msg)
        put_file(str(config["result_url"]), result)
        return code


def main() -> None:
    """Decode the local launch configuration and run the workload."""
    config = json.loads(base64.b64decode(sys.argv[1]))
    sys.exit(run(config, Path(sys.argv[2])))


if __name__ == "__main__":
    main()

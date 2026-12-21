"""Standalone workload runner executed inside the Runpod Pod."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import http.client
import io
import json
import os
import selectors
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - the runner must execute the user's bootstrap.
import sys
import tarfile
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import IO, cast
from urllib.parse import urlsplit

MAX_RESULT_BYTES = 5 * 1024**3 - 5 * 1024**2
TERMINATION_GRACE_SECONDS = 30
UPLOAD_TIMEOUT_SECONDS = 300
SELECT_TIMEOUT_SECONDS = 1
CHUNK_SIZE = 1024 * 1024
HTTP_SUCCESS_LIMIT = 300


def unpack(bundle_path: Path, destination: Path) -> None:
    """Extract a bundle while rejecting unsafe member paths and link types.

    Raises:
        ValueError: The bundle contains an unsafe path, link, or file type.
    """
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with tarfile.open(bundle_path, mode="r:gz") as bundle:
        for item in bundle:
            target = (root / item.name).resolve()
            if target != root and root not in target.parents:
                msg = "unsafe archive path"
                raise ValueError(msg)
            if item.issym() or item.islnk() or not (item.isdir() or item.isfile()):
                msg = "archive links and special files are not accepted"
                raise ValueError(msg)
            if item.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            source = bundle.extractfile(item)
            if source is None:
                msg = "archive member could not be read"
                raise ValueError(msg)
            target.parent.mkdir(parents=True, exist_ok=True)
            with source, target.open("wb") as output:
                while chunk := source.read(CHUNK_SIZE):
                    output.write(chunk)


def digest(path: Path) -> dict[str, int | str]:
    """Return a file's byte count and SHA-256 digest."""
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            value.update(chunk)
    return {"size": path.stat().st_size, "sha256": value.hexdigest()}


def upload_once(url: str, path: Path) -> None:
    """Upload one result archive and fail when the object store rejects it.

    Raises:
        RuntimeError: The object store returned an error status.
    """
    target = urlsplit(url)
    connection = http.client.HTTPSConnection(target.netloc, timeout=UPLOAD_TIMEOUT_SECONDS)
    try:
        connection.putrequest("PUT", target.path + "?" + target.query)
        connection.putheader("Content-Length", str(path.stat().st_size))
        connection.putheader("Content-Type", "application/octet-stream")
        connection.endheaders()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
                connection.send(chunk)
        response = connection.getresponse()
        if response.status >= HTTP_SUCCESS_LIMIT:
            msg = f"result upload failed with HTTP {response.status}"
            raise RuntimeError(msg)
    finally:
        connection.close()


def put_file(url: str, path: Path) -> None:
    """Upload the result to the object-scoped presigned URL, with short retries.

    Raises:
        RuntimeError: All three upload attempts failed.
    """
    failure: OSError | RuntimeError | None = None
    for delay in (0, 5, 15):
        if delay:
            time.sleep(delay)
        try:
            upload_once(url, path)
        except (OSError, RuntimeError) as error:
            failure = error
        else:
            return
    msg = "result upload failed after retries"
    raise RuntimeError(msg) from failure


def _terminate_group(process_id: int, signal_number: int) -> None:
    """Send a signal to the bootstrap process group if it still exists."""
    with suppress(ProcessLookupError):
        os.killpg(process_id, signal_number)


def run_bootstrap(
    project: Path,
    bootstrap: Path,
    stdout_path: Path,
    stderr_path: Path,
    max_runtime_seconds: int,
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
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        process_stdout = process.stdout
        process_stderr = process.stderr
        if process_stdout is None or process_stderr is None:
            msg = "could not capture bootstrap output"
            raise RuntimeError(msg)
        with selectors.DefaultSelector() as selector:
            selector.register(process_stdout, selectors.EVENT_READ, (stdout, sys.stdout.buffer))
            selector.register(process_stderr, selectors.EVENT_READ, (stderr, sys.stderr.buffer))
            deadline = time.monotonic() + max_runtime_seconds
            terminated_at: float | None = None
            timed_out = False
            while selector.get_map():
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
                if not timed_out and now >= deadline:
                    timed_out = True
                    terminated_at = now
                    _terminate_group(process.pid, signal.SIGTERM)
                elif timed_out and terminated_at is not None and now - terminated_at >= TERMINATION_GRACE_SECONDS:
                    _terminate_group(process.pid, signal.SIGKILL)
        return process.wait(), timed_out


def _result_files(root: Path, output: Path) -> dict[str, dict[str, int | str]]:
    """Hash the exact archive member paths for logs and workload outputs.

    Returns:
        A mapping from archive path to byte count and SHA-256 digest.

    Raises:
        RuntimeError: An output contains a link or unsupported file type.
    """
    paths = [("stdout.log", root / "stdout.log"), ("stderr.log", root / "stderr.log")]
    for path in output.rglob("*"):
        if path.is_symlink():
            msg = "output symlinks are not supported"
            raise RuntimeError(msg)
        if path.is_file():
            paths.append((f"outputs/{path.relative_to(output).as_posix()}", path))
        elif not path.is_dir():
            msg = "output special files are not supported"
            raise RuntimeError(msg)
    return {name: digest(path) for name, path in paths}


def write_result(
    root: Path,
    output: Path,
    config: dict[str, object],
    exit_code: int,
    *,
    timed_out: bool,
) -> Path:
    """Create the result archive and its checksummed manifest.

    Returns:
        The result archive path.

    Raises:
        RuntimeError: The result is too large or contains an unsupported output type.
    """
    result = root / "result.tar.gz"
    manifest = {
        "run_id": config["run_id"],
        "exit_code": exit_code,
        "timed_out": timed_out,
        "finished_at": dt.datetime.now(dt.UTC).isoformat(),
        "files": _result_files(root, output),
    }
    with tarfile.open(result, "w:gz") as archive:
        archive.add(root / "stdout.log", arcname="stdout.log")
        archive.add(root / "stderr.log", arcname="stderr.log")
        archive.add(output, arcname="outputs")
        data = json.dumps(manifest, sort_keys=True).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    if result.stat().st_size > MAX_RESULT_BYTES:
        msg = "result archive exceeds the supported 4.995 GiB single-upload limit"
        raise RuntimeError(msg)
    return result


def run(config: dict[str, object], input_bundle: Path) -> int:
    """Run the project's bootstrap, capture logs, and upload outputs.

    Returns:
        The bootstrap exit code.

    Raises:
        TypeError: The launch configuration has an invalid runtime value.
        RuntimeError: The output directory is unsupported or result upload fails.
    """
    with tempfile.TemporaryDirectory(prefix="runpod-cli-") as temp_name:
        root = Path(temp_name)
        unpack(input_bundle, root)
        project = root / "project"
        unpack(root / "project.tar.gz", project)
        output = Path("/runpod-outputs")
        output.mkdir(parents=True, exist_ok=True)
        if output.is_symlink():
            msg = "output directory may not be a symlink"
            raise RuntimeError(msg)
        stdout_path, stderr_path = root / "stdout.log", root / "stderr.log"
        runtime = config.get("max_runtime_seconds")
        if not isinstance(runtime, int):
            msg = "invalid runtime in launch configuration"
            raise TypeError(msg)
        code, timed_out = run_bootstrap(
            project,
            root / "bootstrap.sh",
            stdout_path,
            stderr_path,
            runtime,
        )
        result = write_result(root, output, config, code, timed_out=timed_out)
        put_file(str(config["result_url"]), result)
        return code


def main() -> None:
    """Decode the local launch configuration and run the workload."""
    config = json.loads(base64.b64decode(sys.argv[1]))
    sys.exit(run(config, Path(sys.argv[2])))


if __name__ == "__main__":
    main()

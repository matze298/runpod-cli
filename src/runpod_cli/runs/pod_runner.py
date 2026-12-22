"""Standalone workload runner executed inside the Runpod Pod."""

from __future__ import annotations

import base64
import datetime as dt
import http.client
import json
import os
import selectors
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - the runner must execute the user's bootstrap.
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import IO, cast
from urllib.parse import urlsplit

from runpod_cli.storage.archive import MAX_SINGLE_UPLOAD_BYTES, extract_archive_safely, write_result_archive

TERMINATION_GRACE_SECONDS = 30
UPLOAD_TIMEOUT_SECONDS = 300
SELECT_TIMEOUT_SECONDS = 1
CHUNK_SIZE = 1024 * 1024
HTTP_SUCCESS_LIMIT = 300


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


def run_bootstrap_with_dataset(  # ruff: ignore[too-many-parameters, too-many-positional-parameters] - mirrors bootstrap inputs plus two dataset inputs.
    project: Path,
    bootstrap: Path,
    stdout_path: Path,
    stderr_path: Path,
    runtime: int,
    environment: dict[str, str],
    manifest_url: str,
    dataset_path: Path,
) -> tuple[int, bool]:
    """Stage an optional dataset, then run the ordinary project bootstrap.

    Returns:
        The bootstrap exit code and whether staging reached the runtime limit.
    """
    started_at = time.monotonic()
    try:
        from runpod_cli.datasets.staging import stage_dataset  # ruff: ignore[import-outside-top-level] - included only in dataset runs.

        environment["RUNPOD_DATASET_PATH"] = str(stage_dataset(manifest_url, dataset_path, runtime))
    except (OSError, ValueError, KeyError, TypeError) as error:
        timed_out = time.monotonic() - started_at >= runtime
        stdout_path.touch()
        stderr_path.write_text(f"Dataset staging failed: {type(error).__name__}.\n", encoding="utf-8")
        return 1, timed_out
    remaining = runtime - int(time.monotonic() - started_at)
    if remaining <= 0:
        stdout_path.touch()
        stderr_path.write_text("Dataset staging exceeded the workload runtime.\n", encoding="utf-8")
        return 1, True
    return run_bootstrap(project, bootstrap, stdout_path, stderr_path, remaining, environment)


def run(config: dict[str, object], input_bundle: Path) -> int:
    """Run the project bootstrap, capture logs, and upload outputs.

    Returns:
        The bootstrap exit code.

    Raises:
        TypeError: The launch configuration has an invalid runtime value.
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
        dataset_path = config.get("dataset_path")
        if dataset_path is not None:
            environment["RUNPOD_DATASET_PATH"] = str(dataset_path)
        if dataset_manifest_url:
            code, timed_out = run_bootstrap_with_dataset(
                project=project,
                bootstrap=root / "bootstrap.sh",
                stdout_path=stdout_path,
                stderr_path=stderr_path,
                runtime=runtime,
                environment=environment,
                manifest_url=str(dataset_manifest_url),
                dataset_path=Path(str(dataset_path)),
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
        for key in ("experiment_name", "experiment_config_sha256"):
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

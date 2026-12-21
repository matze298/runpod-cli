"""Tests for detached submission and result archives."""

import io
import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - package import smoke test runs the fixed local interpreter command.
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from runpod_cli.detached_service import create_detached_pod
from runpod_cli.pod_launcher import POD_BOOTSTRAP
from runpod_cli.pod_runner import run_bootstrap
from runpod_cli.run_archive import (
    extract_result_archive,
    package_detached_run_inputs,
    write_result_archive,
)


def _archive(run_id: str, *, name: str = "outputs/model.bin") -> bytes:
    """Build a small result archive for local extraction tests.

    Returns:
        Compressed tar archive bytes.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        output = tarfile.TarInfo(name)
        output.size = 3
        archive.addfile(output, io.BytesIO(b"run"))
        manifest = json.dumps({"run_id": run_id, "exit_code": 0}).encode()
        metadata = tarfile.TarInfo("manifest.json")
        metadata.size = len(manifest)
        archive.addfile(metadata, io.BytesIO(manifest))
    return buffer.getvalue()


def test_input_bundle_contains_standalone_pod_modules(tmp_path: Path) -> None:
    """Ship the runner and shared archive code as files in the input bundle."""
    # GIVEN a local source archive and bootstrap script
    source = tmp_path / "project.tar.gz"
    bootstrap = tmp_path / "bootstrap.sh"
    source.touch()
    bootstrap.write_text("exit 0\n")

    # WHEN inputs are packaged for the Pod
    bundle = package_detached_run_inputs(source, bootstrap)

    # THEN the packaged CLI modules are valid and import as a package
    package_root = tmp_path / "pod-root"
    package_root.mkdir()
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:gz") as archive:
        for name in ("runpod_cli/pod_runner.py", "runpod_cli/run_archive.py"):
            source_file = archive.extractfile(name)
            assert source_file is not None
            module_path = package_root / name
            module_path.parent.mkdir(exist_ok=True)
            code = source_file.read()
            module_path.write_bytes(code)
            compile(code, name, "exec")
        (package_root / "runpod_cli/__init__.py").touch()
    compile(POD_BOOTSTRAP, "pod_bootstrap.py", "exec")
    subprocess.run([sys.executable, "-c", "import runpod_cli.pod_runner"], cwd=package_root, check=True)


def test_result_archive_keeps_run_metadata_and_outputs(tmp_path: Path) -> None:
    """Write logs and outputs under stable paths with small run metadata."""
    # GIVEN runner logs and one output file
    root = tmp_path / "runner"
    output = tmp_path / "runpod-outputs"
    root.mkdir()
    output.mkdir()
    (root / "stdout.log").write_bytes(b"hello\n")
    (root / "stderr.log").write_bytes(b"")
    (output / "model.bin").write_bytes(b"run")

    # WHEN the shared result writer creates an archive
    result = write_result_archive(root, output, {"run_id": "run-1", "exit_code": 0})

    # THEN it contains outputs and the run manifest
    target = tmp_path / "download"
    extract_result_archive(result, target, "run-1")
    assert (target / "outputs/model.bin").read_bytes() == b"run"
    assert json.loads((target / "manifest.json").read_text())["run_id"] == "run-1"


def test_result_archive_rejects_output_directory_symlink(tmp_path: Path) -> None:
    """Reject a symlink at the output root before archiving its target."""
    # GIVEN a result root and output path that points to another directory
    root = tmp_path / "runner"
    root.mkdir()
    (root / "stdout.log").touch()
    (root / "stderr.log").touch()
    outside = tmp_path / "outside"
    outside.mkdir()
    output = tmp_path / "runpod-outputs"
    output.symlink_to(outside, target_is_directory=True)

    # WHEN result archive writing checks the output tree
    with pytest.raises(ValueError, match="symlink"):
        write_result_archive(root, output, {"run_id": "run-1"})

    # THEN the symlink target is not archived


def test_result_extraction_rejects_unsafe_paths(tmp_path: Path) -> None:
    """Reject archive paths that escape the temporary extraction directory."""
    # GIVEN a result archive containing a parent traversal
    result = tmp_path / "result.tar.gz"
    result.write_bytes(_archive("run-1", name="../escape"))

    # WHEN it is extracted
    with pytest.raises(ValueError, match="unsafe path"):
        extract_result_archive(result, tmp_path / "download", "run-1")

    # THEN no file is written outside the destination
    assert not (tmp_path / "escape").exists()


def test_pod_runner_captures_logs_and_enforces_workload_deadline(tmp_path: Path) -> None:
    """Capture bootstrap output and terminate a workload when its time expires."""
    # GIVEN a bootstrap that writes both output streams
    project = tmp_path / "project"
    project.mkdir()
    bootstrap = tmp_path / "bootstrap.sh"
    stdout_path, stderr_path = tmp_path / "stdout.log", tmp_path / "stderr.log"
    bootstrap.write_text('echo "from stdout"; echo "from stderr" >&2\n')

    # WHEN it is run within its time allowance
    exit_code, timed_out = run_bootstrap(project, bootstrap, stdout_path, stderr_path, 5)

    # THEN both log files are captured and the command succeeds
    assert exit_code == 0
    assert not timed_out
    assert stdout_path.read_text() == "from stdout\n"
    assert stderr_path.read_text() == "from stderr\n"

    # WHEN a sleeping workload exceeds its allowance
    bootstrap.write_text("sleep 10\n")
    exit_code, timed_out = run_bootstrap(project, bootstrap, stdout_path, stderr_path, 1)

    # THEN the runner terminates it
    assert timed_out
    assert exit_code != 0


def test_pod_runner_enforces_deadline_after_bootstrap_closes_output(tmp_path: Path) -> None:
    """Keep the runtime deadline active after both output pipes close."""
    # GIVEN a bootstrap that closes its inherited output pipes and then sleeps
    project = tmp_path / "project"
    project.mkdir()
    bootstrap = tmp_path / "bootstrap.sh"
    bootstrap.write_text("exec >/dev/null 2>&1; sleep 10\n")

    # WHEN the runner applies a one-second workload deadline
    exit_code, timed_out = run_bootstrap(project, bootstrap, tmp_path / "stdout.log", tmp_path / "stderr.log", 1)

    # THEN the process is stopped at the deadline despite having no open output pipes
    assert timed_out
    assert exit_code != 0


def test_detached_pod_uses_native_lifecycle_controls() -> None:
    """Create a one-shot Pod with a hard stop deadline."""
    # GIVEN a Runpod create API fixture
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"id": "pod-1"})

    # WHEN a detached Pod is created
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        pod_id = create_detached_pod(
            client,
            api_key="key",
            name="runpod-cli-run",
            image="image@sha256:" + "a" * 64,
            gpu_type="gpu",
            disk_gb=50,
            args="python -c pass",
            stop_at=datetime(2030, 1, 1, tzinfo=UTC),
        )

    # THEN Runpod owns Pod shutdown when the entrypoint exits or reaches stopAt
    body = json.loads(requests[0].content)
    assert pod_id == "pod-1"
    assert body["restarts"] == {"policy": "NEVER", "terminateOnExit": True}
    assert body["stopAt"] == "2030-01-01T00:00:00Z"


def test_ambiguous_pod_create_reconciles_by_unique_name() -> None:
    """Look up an ambiguously created Pod instead of risking a duplicate."""
    # GIVEN a create request whose response is lost after the Pod is created
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.method == "POST":
            message = "connection dropped after create"
            raise httpx.ConnectError(message, request=request)
        return httpx.Response(
            200,
            json={"pods": [{"id": "pod-1", "name": "runpod-cli-run"}], "pagination": {"hasNextPage": False}},
        )

    # WHEN submission reconciles by the unique generated name
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        pod_id = create_detached_pod(
            client,
            api_key="key",
            name="runpod-cli-run",
            image="image@sha256:" + "a" * 64,
            gpu_type="gpu",
            disk_gb=50,
            args="python -c pass",
            stop_at=datetime(2030, 1, 1, tzinfo=UTC),
        )

    # THEN exactly one Pod is identified, with no second create request
    assert pod_id == "pod-1"
    assert calls == ["POST", "GET"]

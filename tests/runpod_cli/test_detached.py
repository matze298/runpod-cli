"""Tests for detached run creation and archive retrieval."""

import hashlib
import io
import json
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from runpod_cli.detached_service import DetachedPodRequest, create_detached_pod
from runpod_cli.errors import SubmissionError
from runpod_cli.pod_launcher import POD_BOOTSTRAP
from runpod_cli.pod_runner import run_bootstrap, write_result
from runpod_cli.run_archive import extract_verified_result, package_inputs


def _result_archive(run_id: str, *, files: dict[str, bytes] | None = None) -> bytes:
    """Build a small archive with a matching checksummed manifest.

    Returns:
        A complete result archive.
    """
    payloads = (
        {"stdout.log": b"hello\n", "stderr.log": b"", "outputs/model.bin": b"weights"} if files is None else files
    )
    manifest = {
        "run_id": run_id,
        "exit_code": 0,
        "files": {
            name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in payloads.items()
        },
    }
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w:gz") as archive:
        for name, data in payloads.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        encoded = json.dumps(manifest).encode()
        member = tarfile.TarInfo("manifest.json")
        member.size = len(encoded)
        archive.addfile(member, io.BytesIO(encoded))
    return result.getvalue()


def test_input_bundle_includes_standalone_pod_runner(tmp_path: Path) -> None:
    """Ship the runner as a file in the bundle and check its Python syntax."""
    source = tmp_path / "project.tar.gz"
    bootstrap = tmp_path / "bootstrap.sh"
    source.touch()
    bootstrap.write_text("exit 0\n")

    bundle = package_inputs(source, bootstrap)

    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:gz") as archive:
        runner = archive.extractfile("pod_runner.py")
        assert runner is not None
        compile(runner.read(), "pod_runner.py", "exec")
    compile(POD_BOOTSTRAP, "pod_bootstrap.py", "exec")


def test_result_manifest_paths_match_result_archive(tmp_path: Path) -> None:
    """Manifest paths for output files match their archived paths."""
    root = tmp_path / "runner"
    output = tmp_path / "runpod-outputs"
    root.mkdir()
    output.mkdir()
    (root / "stdout.log").write_bytes(b"hello\n")
    (root / "stderr.log").write_bytes(b"")
    (output / "model.bin").write_bytes(b"weights")

    result = write_result(root, output, {"run_id": "run-1"}, 0, timed_out=False)

    with tarfile.open(result, "r:gz") as archive:
        manifest_file = archive.extractfile("manifest.json")
        assert manifest_file is not None
        manifest = json.loads(manifest_file.read())
    assert set(manifest["files"]) == {"stdout.log", "stderr.log", "outputs/model.bin"}


def test_pod_runner_captures_logs_and_enforces_workload_deadline(tmp_path: Path) -> None:
    """Capture bootstrap output and terminate a workload when its time expires."""
    project = tmp_path / "project"
    project.mkdir()
    bootstrap = tmp_path / "bootstrap.sh"
    stdout_path, stderr_path = tmp_path / "stdout.log", tmp_path / "stderr.log"
    bootstrap.write_text('echo "from stdout"; echo "from stderr" >&2\n')

    exit_code, timed_out = run_bootstrap(project, bootstrap, stdout_path, stderr_path, 5)

    assert exit_code == 0
    assert not timed_out
    assert stdout_path.read_text() == "from stdout\n"
    assert stderr_path.read_text() == "from stderr\n"

    bootstrap.write_text("sleep 10\n")
    exit_code, timed_out = run_bootstrap(project, bootstrap, stdout_path, stderr_path, 1)

    assert timed_out
    assert exit_code != 0


def test_detached_pod_request_includes_both_lifecycle_controls() -> None:
    """Create a one-shot Pod with a hard stop deadline."""
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"id": "pod-1"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        pod_id = create_detached_pod(
            client,
            DetachedPodRequest(
                api_key="key",
                name="runpod-cli-run",
                image="image@sha256:" + "a" * 64,
                gpu_type="gpu",
                disk_gb=50,
                args="python -c pass",
                stop_at=datetime(2030, 1, 1, tzinfo=UTC),
            ),
        )

    body = json.loads(requests[0].content)
    assert pod_id == "pod-1"
    assert body["restarts"] == {"policy": "NEVER", "terminateOnExit": True}
    assert body["stopAt"] == "2030-01-01T00:00:00Z"


def test_ambiguous_create_is_reconciled_by_exact_unique_name() -> None:
    """A lost create response is looked up, never blindly retried."""
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.method == "POST":
            msg = "connection dropped after create"
            raise httpx.ConnectError(msg, request=request)
        return httpx.Response(
            200,
            json={"pods": [{"id": "pod-1", "name": "runpod-cli-run"}], "pagination": {"hasNextPage": False}},
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        pod_id = create_detached_pod(
            client,
            DetachedPodRequest(
                api_key="key",
                name="runpod-cli-run",
                image="image@sha256:" + "a" * 64,
                gpu_type="gpu",
                disk_gb=50,
                args="python -c pass",
                stop_at=datetime(2030, 1, 1, tzinfo=UTC),
            ),
        )

    assert pod_id == "pod-1"
    assert calls == ["POST", "GET"]


def test_verified_result_extracts_to_new_directory(tmp_path: Path) -> None:
    """Publish results only after every manifest checksum is verified."""
    target = tmp_path / "runs" / "run-1"
    archive_path = tmp_path / "result.tar.gz"
    archive_path.write_bytes(_result_archive("run-1"))

    extract_verified_result(archive_path, "run-1", target)

    assert (target / "stdout.log").read_bytes() == b"hello\n"
    assert (target / "outputs" / "model.bin").read_bytes() == b"weights"
    assert json.loads((target / "manifest.json").read_text())["run_id"] == "run-1"


@pytest.mark.parametrize("archive", [_result_archive("other"), b"not an archive"])
def test_invalid_result_is_not_published(archive: bytes, tmp_path: Path) -> None:
    """Reject corrupt or mismatched run results without leaving files."""
    target = tmp_path / "run-1"

    with pytest.raises(SubmissionError):
        extract_verified_result(archive, "run-1", target)

    assert not target.exists()


def test_checksum_mismatch_is_not_published(tmp_path: Path) -> None:
    """Reject a valid tar whose manifest does not match file bytes."""
    data = _result_archive("run-1", files={"stdout.log": b"changed"})
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        files = {}
        for member in archive.getmembers():
            if member.isfile():
                source = archive.extractfile(member)
                assert source is not None
                with source:
                    files[member.name] = source.read()
    manifest = json.loads(files["manifest.json"])
    manifest["files"]["stdout.log"]["sha256"] = "0" * 64
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name, original in files.items():
            contents = json.dumps(manifest).encode() if name == "manifest.json" else original
            member = tarfile.TarInfo(name)
            member.size = len(contents)
            archive.addfile(member, io.BytesIO(contents))

    with pytest.raises(SubmissionError, match="checksum"):
        extract_verified_result(output.getvalue(), "run-1", tmp_path / "run-1")
    assert not (tmp_path / "run-1").exists()

"""Tests for detached run creation and archive retrieval."""

import hashlib
import io
import json
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from runpod_cli.detached import PodCreateOptions, create_detached_pod, extract_verified_result
from runpod_cli.errors import SubmissionError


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


def test_detached_pod_request_includes_both_lifecycle_controls() -> None:
    """Create a one-shot Pod with a hard stop deadline."""
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"id": "pod-1"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        pod_id = create_detached_pod(
            client,
            PodCreateOptions(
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
            PodCreateOptions(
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

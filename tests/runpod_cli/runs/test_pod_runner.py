"""Tests for optional Pod dataset staging."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Self

import pytest

from runpod_cli.datasets import staging
from runpod_cli.datasets.staging import DatasetManifest, stage_dataset
from runpod_cli.runs import pod_runner

if TYPE_CHECKING:
    from pathlib import Path


class _Response:
    """Provide a context-managed byte response for URL tests."""

    def __init__(self, data: bytes) -> None:
        """Wrap one fixed response body."""
        self.data = data

    def __enter__(self) -> Self:
        """Return the context-managed response."""
        return self

    def __exit__(self, *_: object) -> None:
        """Close the fake response body."""
        self.data = b""

    def read(self, size: int = -1) -> bytes:
        """Return the requested bytes from the response body."""
        if size < 0:
            data, self.data = self.data, b""
        else:
            data, self.data = self.data[:size], self.data[size:]
        return data


def test_stage_dataset_downloads_manifest_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Download selected files into the requested dataset directory."""
    # GIVEN a manifest that points to one nested file
    payload = b"dataset"
    manifest = json.dumps([{"url": "https://data.invalid/object", "path": "nested/train.bin"}]).encode()

    def open_response(url: str, *, timeout: int) -> _Response:
        del timeout
        return _Response(manifest if url == "https://meta.invalid/list" else payload)

    monkeypatch.setattr("runpod_cli.datasets.staging.urlopen", open_response)

    # WHEN the manifest is loaded and staged
    destination = stage_dataset("https://meta.invalid/list", tmp_path / "dataset", 30)

    # THEN the selected payload is written beneath the dataset directory
    assert (destination / "nested" / "train.bin").read_bytes() == payload


def test_stage_dataset_rejects_path_traversal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject manifest paths that escape the dataset directory."""
    # GIVEN a manifest with a parent path
    manifest = json.dumps([{"url": "https://data.invalid/object", "path": "../outside"}]).encode()
    monkeypatch.setattr("runpod_cli.datasets.staging.urlopen", lambda *_args, **_kwargs: _Response(manifest))

    # WHEN staging is attempted
    # THEN the path escape is rejected
    with pytest.raises(ValueError, match="unsafe dataset path"):
        DatasetManifest.load("https://meta.invalid/list", 30).stage(tmp_path / "dataset", 30)


def test_dataset_staging_overrun_is_recorded_as_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Report staging that finishes past the runtime as a timeout."""
    # GIVEN staging completes after the configured runtime
    monkeypatch.setattr(staging, "stage_dataset", lambda *_args: tmp_path / "dataset")
    monotonic = iter((0.0, 6.0))
    monkeypatch.setattr(pod_runner, "time", SimpleNamespace(monotonic=lambda: next(monotonic)))
    monkeypatch.setattr(pod_runner, "run_bootstrap", lambda *_args: pytest.fail("bootstrap should not run"))

    # WHEN the runner prepares the workload
    code, timed_out = pod_runner.run_bootstrap_with_dataset(
        project=tmp_path,
        bootstrap=tmp_path / "bootstrap.sh",
        stdout_path=tmp_path / "stdout",
        stderr_path=tmp_path / "stderr",
        runtime=5,
        environment={},
        manifest_url="url",
        dataset_path=tmp_path / "data",
    )

    # THEN the bootstrap is skipped and the timeout is recorded
    assert (code, timed_out) == (1, True)
    assert (tmp_path / "stderr").read_text(encoding="utf-8") == "Dataset staging exceeded the workload runtime.\n"


def test_dataset_timeout_error_is_recorded_as_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Report a staging timeout even though it is also an operating system error."""
    # GIVEN staging raises a TimeoutError at the runtime limit

    def timeout(*_args: object) -> Path:
        raise TimeoutError

    monkeypatch.setattr(staging, "stage_dataset", timeout)
    monotonic = iter((0.0, 5.0))
    monkeypatch.setattr(pod_runner, "time", SimpleNamespace(monotonic=lambda: next(monotonic)))

    # WHEN the runner records the staging failure
    code, timed_out = pod_runner.run_bootstrap_with_dataset(
        project=tmp_path,
        bootstrap=tmp_path / "bootstrap.sh",
        stdout_path=tmp_path / "stdout",
        stderr_path=tmp_path / "stderr",
        runtime=5,
        environment={},
        manifest_url="url",
        dataset_path=tmp_path / "data",
    )

    # THEN the failure is marked as a timeout
    assert (code, timed_out) == (1, True)

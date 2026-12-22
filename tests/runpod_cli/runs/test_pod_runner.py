"""Tests for optional Pod dataset staging."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Self

import pytest

from runpod_cli.datasets import staging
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
    payload = b"dataset"
    manifest = json.dumps([{"url": "https://data.invalid/object", "path": "nested/train.bin"}]).encode()

    def open_response(url: str, *, timeout: int) -> _Response:
        del timeout
        return _Response(manifest if url == "https://meta.invalid/list" else payload)

    monkeypatch.setattr(staging, "urlopen", open_response)

    destination = staging.stage_dataset("https://meta.invalid/list", tmp_path / "dataset", 30)

    assert (destination / "nested" / "train.bin").read_bytes() == payload


def test_stage_dataset_rejects_path_traversal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject manifest paths that escape the dataset directory."""
    manifest = json.dumps([{"url": "https://data.invalid/object", "path": "../outside"}]).encode()
    monkeypatch.setattr(staging, "urlopen", lambda *_args, **_kwargs: _Response(manifest))

    with pytest.raises(ValueError, match="unsafe dataset path"):
        staging.stage_dataset("https://meta.invalid/list", tmp_path / "dataset", 30)


def test_dataset_staging_overrun_is_recorded_as_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Report staging that finishes past the runtime as a timeout."""
    monkeypatch.setattr(staging, "stage_dataset", lambda *_args: tmp_path / "dataset")
    monotonic = iter((0.0, 6.0))
    monkeypatch.setattr(pod_runner, "time", SimpleNamespace(monotonic=lambda: next(monotonic)))
    monkeypatch.setattr(pod_runner, "run_bootstrap", lambda *_args: pytest.fail("bootstrap should not run"))

    code, timed_out = pod_runner.run_with_dataset(
        tmp_path, tmp_path / "bootstrap.sh", tmp_path / "stdout", tmp_path / "stderr", 5, {}, "url", tmp_path / "data"
    )

    assert (code, timed_out) == (1, True)
    assert (tmp_path / "stderr").read_text(encoding="utf-8") == "Dataset staging exceeded the workload runtime.\n"


def test_dataset_timeout_error_is_recorded_as_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Report a staging timeout even though it is also an operating system error."""

    def timeout(*_args: object) -> Path:
        raise TimeoutError

    monkeypatch.setattr(staging, "stage_dataset", timeout)
    monotonic = iter((0.0, 5.0))
    monkeypatch.setattr(pod_runner, "time", SimpleNamespace(monotonic=lambda: next(monotonic)))

    code, timed_out = pod_runner.run_with_dataset(
        tmp_path, tmp_path / "bootstrap.sh", tmp_path / "stdout", tmp_path / "stderr", 5, {}, "url", tmp_path / "data"
    )

    assert (code, timed_out) == (1, True)

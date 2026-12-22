"""Tests for Pod dataset staging."""

import json
from pathlib import Path
from typing import Self

import pytest

from runpod_cli.runs import pod_runner


class Response:
    """Provide a context-managed byte response for URL tests."""

    def __init__(self, data: bytes) -> None:
        """Create one response from fixed bytes."""
        self.data = data
        self.status = 200

    def __enter__(self) -> Self:
        """Enter the response context.

        Returns:
            This response object.
        """
        return self

    def __exit__(self, *_: object) -> None:
        """Close the response context."""
        self.data = b""

    def read(self, _size: int = -1) -> bytes:
        """Return the remaining response bytes."""
        data, self.data = self.data, b""
        return data


def test_stage_dataset_downloads_manifest_paths_and_checks_sizes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stage a selected object at its prefix-relative path."""
    # GIVEN a one-object signed manifest
    payload = b"dataset"
    manifest = json.dumps(
        [{"url": "https://data.invalid/object", "path": "nested/train.bin", "size": 7, "etag": '"v1"'}]
    ).encode()

    def open_response(request: object, timeout: int) -> Response:
        del timeout
        data = manifest if request == "https://meta.invalid/list" else payload
        return Response(data)

    monkeypatch.setattr(pod_runner, "urlopen", open_response)

    # WHEN the dataset is staged
    destination = pod_runner.stage_dataset("https://meta.invalid/list", tmp_path / "dataset", 30)

    # THEN the selected relative path contains verified bytes
    assert (destination / "nested" / "train.bin").read_bytes() == payload


def test_stage_dataset_rejects_path_traversal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject manifest paths that escape the staging directory."""
    manifest = json.dumps(
        [{"url": "https://data.invalid/object", "path": "../outside", "size": 1, "etag": '"v1"'}]
    ).encode()

    def open_manifest(_request: object, timeout: int) -> Response:
        del timeout
        return Response(manifest)

    monkeypatch.setattr(pod_runner, "urlopen", open_manifest)
    with pytest.raises(ValueError, match="unsafe relative path"):
        pod_runner.stage_dataset("https://meta.invalid/list", tmp_path / "dataset", 30)

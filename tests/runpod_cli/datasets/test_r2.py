"""Tests for private R2 dataset selections."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest

from runpod_cli.datasets.r2 import R2Dataset
from runpod_cli.errors import SubmissionInputError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from runpod_cli.storage.backend import RunStorage


class FakeClient:
    """Return a fixed S3 listing and scoped signed URLs."""

    @staticmethod
    def get_paginator(operation: str) -> FakePaginator:
        """Return the S3 listing paginator."""
        assert operation == "list_objects_v2"
        return FakePaginator()

    @staticmethod
    def generate_presigned_url(operation: str, *, Params: dict[str, str], ExpiresIn: int) -> str:  # ruff: ignore[non-lowercase-parameter-name] - S3 API keyword names.
        """Return a stable signed URL for the requested object."""
        del ExpiresIn
        return f"https://r2.invalid/{operation}/{Params['Key']}"


class FakePaginator:
    """Return one nested dataset and one folder marker."""

    @staticmethod
    def paginate(**kwargs: object) -> Iterator[dict[str, object]]:
        """Yield the matching object listing."""
        if kwargs["Prefix"] == "datasets/project/empty/":
            yield {"Contents": []}
            return
        yield {
            "Contents": [
                {"Key": "datasets/project/v1/train.csv"},
                {"Key": "datasets/project/v1/nested/test.csv"},
                {"Key": "datasets/project/v1/"},
            ]
        }


class FakeStorage:
    """Capture the optional manifest write."""

    def __init__(self) -> None:
        """Initialize an in-memory object store."""
        self.client = FakeClient()
        self.bucket = "private"
        self.writes: dict[str, bytes] = {}

    @staticmethod
    def run_prefix(run_id: str) -> str:
        """Return the run-scoped object prefix."""
        return f"runs/{run_id}/"

    def put(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> None:
        """Capture the manifest write."""
        assert content_type == "application/json"
        self.writes[key] = data


def test_r2_dataset_creates_optional_file_manifest() -> None:
    """Create a transfer manifest scoped to the selected prefix."""
    storage = FakeStorage()
    dataset = R2Dataset.from_environment("v1/", {"R2_DATASET_PREFIX": "datasets/project/"})

    url = dataset.create_manifest_url(cast("RunStorage", storage), "run-1", 3600)

    assert url == "https://r2.invalid/get_object/runs/run-1/dataset.json"
    assert storage.writes.keys() == {"runs/run-1/dataset.json"}
    assert storage.writes["runs/run-1/dataset.json"] == (
        b'[{"url": "https://r2.invalid/get_object/datasets/project/v1/train.csv", "path": "train.csv"}, '
        b'{"url": "https://r2.invalid/get_object/datasets/project/v1/nested/test.csv", "path": "nested/test.csv"}]'
    )


def test_r2_dataset_requires_a_safe_prefix() -> None:
    """Require a configured R2 scope and a relative selector."""
    with pytest.raises(SubmissionInputError, match="R2_DATASET_PREFIX"):
        R2Dataset.from_environment("v1/", {})
    with pytest.raises(SubmissionInputError, match="outside runs/"):
        R2Dataset.from_environment("../runs/", {"R2_DATASET_PREFIX": "datasets/project/"})


def test_r2_dataset_rejects_an_empty_directory_selection() -> None:
    """Report a selected directory that contains no files."""
    storage = FakeStorage()
    dataset = R2Dataset.from_environment("empty/", {"R2_DATASET_PREFIX": "datasets/project/"})

    with pytest.raises(SubmissionInputError, match="did not match any files"):
        dataset.create_manifest_url(cast("RunStorage", storage), "run-1", 3600)

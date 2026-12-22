"""Tests for R2 dataset preparation."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest
from pydantic import ValidationError

from runpod_cli.datasets.r2 import R2Dataset
from runpod_cli.errors import SubmissionInputError
from runpod_cli.experiments import DatasetSettings

if TYPE_CHECKING:
    from runpod_cli.storage.provider import StorageProvider


class FakeStorage:
    """Provide in-memory object operations for provider boundary tests."""

    def __init__(self, keys: list[str] | None = None) -> None:
        """Initialize an object listing and write capture."""
        self.keys = keys or []
        self.writes: dict[str, bytes] = {}

    def list_keys(self, prefix: str) -> list[str]:
        """Return keys under the requested dataset prefix."""
        return [key for key in self.keys if key.startswith(prefix)]

    def exists(self, key: str) -> bool:
        """Check for an exact object key.

        Returns:
            Whether the key is present.
        """
        return key in self.keys

    @staticmethod
    def presign(key: str, *, operation: str, expires_seconds: int) -> str:
        """Return a stable URL for one object operation."""
        return f"https://r2.invalid/{operation}/{key}?expires={expires_seconds}"

    def put(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> None:
        """Capture the manifest write."""
        del content_type
        self.writes[key] = data

    @staticmethod
    def run_prefix(run_id: str) -> str:
        """Return the run-scoped key prefix."""
        return f"runs/{run_id}/"


def test_r2_dataset_prepares_signed_manifest_for_selected_prefix() -> None:
    """List and presign files beneath the selected R2 prefix."""
    # GIVEN a dataset provider and separate source and output stores
    source = FakeStorage(["datasets/project/v1/train.csv", "datasets/project/v1/nested/test.csv"])
    output = FakeStorage()
    settings = DatasetSettings(prefix="datasets/project", selector="v1/")
    dataset = R2Dataset.from_settings(settings, cast("StorageProvider", source))

    # WHEN the provider prepares a run
    plan = dataset.prepare_for_run("run-1", 3600, cast("StorageProvider", output))

    # THEN the manifest is stored with signed source URLs and the Pod path is returned
    assert plan.pod_path == "/runpod-datasets/run-1"
    assert plan.manifest_url == "https://r2.invalid/get_object/runs/run-1/dataset.json?expires=3600"
    assert output.writes["runs/run-1/dataset.json"] == (
        b'[{"url": "https://r2.invalid/get_object/datasets/project/v1/train.csv?expires=3600", "path": "train.csv"}, '
        b'{"url": "https://r2.invalid/get_object/datasets/project/v1/nested/test.csv?expires=3600", '
        b'"path": "nested/test.csv"}]'
    )


def test_r2_dataset_settings_reject_absolute_or_parent_paths() -> None:
    """Reject dataset paths that can escape their configured prefix."""
    # GIVEN provider settings containing unsafe paths
    # WHEN the settings are parsed
    # THEN Pydantic rejects both path components
    with pytest.raises(ValidationError):
        DatasetSettings(prefix="datasets/project", selector="../secret")
    with pytest.raises(ValidationError):
        DatasetSettings(prefix="/datasets/project", selector="v1/")


def test_r2_dataset_rejects_empty_prefix_selection() -> None:
    """Reject a selected directory that contains no objects."""
    # GIVEN a valid dataset configuration with no matching R2 objects
    source = FakeStorage()
    output = FakeStorage()
    dataset = R2Dataset.from_settings(
        DatasetSettings(prefix="datasets/project", selector="empty/"), cast("StorageProvider", source)
    )

    # WHEN the provider prepares the run
    # THEN it reports that no files matched
    with pytest.raises(SubmissionInputError, match="did not match any files"):
        dataset.prepare_for_run("run-1", 3600, cast("StorageProvider", output))


def test_r2_dataset_stores_manifest_in_output_storage() -> None:
    """Keep the temporary manifest with the run's output records."""
    # GIVEN distinct dataset and output buckets
    source = FakeStorage(["datasets/project/v1/data.bin"])
    output = FakeStorage()
    dataset = R2Dataset.from_settings(
        DatasetSettings(prefix="datasets/project", selector="v1/data.bin"), cast("StorageProvider", source)
    )

    # WHEN the provider prepares the run
    dataset.prepare_for_run("run-1", 3600, cast("StorageProvider", output))

    # THEN only the output store receives the temporary manifest
    assert output.writes.keys() == {"runs/run-1/dataset.json"}
    assert source.writes == {}

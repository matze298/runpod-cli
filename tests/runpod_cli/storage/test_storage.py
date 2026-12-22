"""Tests for the private detached-run object store."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError
from runpod_cli.storage.archive import download_run_result_from_storage
from runpod_cli.storage.backend import RunStorage


class FakePaginator:
    """Return deterministic pages for run-prefix deletion."""

    @staticmethod
    def paginate(**_: object) -> Iterator[dict[str, object]]:
        """Yield two pages of records."""
        yield {"Contents": [{"Key": "runs/a1/result.tar.gz"}]}
        yield {"Contents": [{"Key": "runs/a1/request.json"}]}


class FakeBody:
    """Stream a fixed object body in chunks."""

    @staticmethod
    def iter_chunks(*, chunk_size: int) -> Iterator[bytes]:
        """Yield body chunks no larger than the requested size."""
        del chunk_size
        yield b"archive"

    @staticmethod
    def read() -> bytes:
        """Return the complete fake object."""
        return b"archive"


class FakeS3:
    """Capture S3 operations without network access."""

    def __init__(self) -> None:
        """Create an empty operation log."""
        self.calls: list[tuple[str, dict[str, object]]] = []

    def get_paginator(self, operation: str) -> FakePaginator:
        """Return a fake paginator for the requested list operation."""
        self.calls.append(("paginator", {"operation": operation}))
        return FakePaginator()

    @staticmethod
    def get_object(**_: object) -> dict[str, object]:
        """Return a streamed fake object."""
        return {"Body": FakeBody()}

    def delete_objects(self, **kwargs: object) -> dict[str, object]:
        """Capture a page deletion request.

        Returns:
            An empty successful response.
        """
        self.calls.append(("delete", kwargs))
        return {}

    def generate_presigned_url(self, operation: str, **kwargs: object) -> str:
        """Capture the requested presigned URL scope.

        Returns:
            A deterministic example URL.
        """
        self.calls.append(("presign", {"operation": operation, **kwargs}))
        return "https://example.invalid/signed"


class FakeDatasetS3:
    """Provide object metadata for exact and prefix selections."""

    @staticmethod
    def head_object(**_: object) -> dict[str, object]:
        """Return the fixture object metadata."""
        return {"ContentLength": 5, "ETag": '"etag-a"'}

    @staticmethod
    def get_paginator(_operation: str) -> object:
        """Return a paginator containing nested data and a folder marker."""

        class DatasetPages:
            @staticmethod
            def paginate(**_: object) -> Iterator[dict[str, object]]:
                yield {
                    "Contents": [
                        {"Key": "datasets/nfl/v1/train.csv", "Size": 5, "ETag": '"etag-a"'},
                        {"Key": "datasets/nfl/v1/nested/test.csv", "Size": 7, "ETag": '"etag-b"'},
                        {"Key": "datasets/nfl/v1/", "Size": 0, "ETag": '"marker"'},
                    ]
                }

        return DatasetPages()


def test_presign_targets_one_exact_run_object() -> None:
    """A Pod receives a URL scoped to the result object only."""
    client = FakeS3()

    url = RunStorage(client, "private").presign("runs/a1/result.tar.gz", operation="put_object", expires_seconds=3600)

    assert url == "https://example.invalid/signed"
    assert client.calls[0][1] == {
        "operation": "put_object",
        "Params": {"Bucket": "private", "Key": "runs/a1/result.tar.gz"},
        "ExpiresIn": 3600,
    }


def test_list_request_keys_and_stream_download(tmp_path: Path) -> None:
    """Discover persisted run metadata and download results to disk."""
    storage = RunStorage(FakeS3(), "private")
    target = tmp_path / "result.tar.gz"

    assert storage.list_request_keys() == ["runs/a1/request.json"]
    storage.download_to("runs/a1/result.tar.gz", target)
    assert target.read_bytes() == b"archive"


def test_select_dataset_supports_exact_objects_and_recursive_prefixes() -> None:
    """Resolve exact object and recursive prefix selectors."""
    # GIVEN a private dataset scope with one file and a nested prefix
    storage = RunStorage(FakeDatasetS3(), "private")

    # WHEN an exact key and a trailing-slash directory prefix are selected
    exact = storage.select_dataset("v1/train.csv", "datasets/nfl/")
    nested = storage.select_dataset("v1/", "datasets/nfl/")

    # THEN object paths remain relative and folder markers are ignored
    assert exact[0].relative_path == "v1/train.csv"
    assert [item.relative_path for item in nested] == ["nested/test.csv", "train.csv"]


def test_delete_run_follows_all_pages_but_rejects_bad_ids() -> None:
    """Delete every listed object under one run prefix only."""
    client = FakeS3()
    storage = RunStorage(client, "private")

    assert storage.delete_run("a1") == 2  # ruff: ignore[magic-value-comparison] - exactly two fake pages are configured.
    delete_arguments = [call[1] for call in client.calls if call[0] == "delete"]
    delete_objects = []
    for arguments in delete_arguments:
        deletion = arguments["Delete"]
        assert isinstance(deletion, dict)
        delete_objects.append(deletion["Objects"])
    assert delete_objects == [
        [{"Key": "runs/a1/result.tar.gz"}],
        [{"Key": "runs/a1/request.json"}],
    ]
    with pytest.raises(SubmissionError, match="Run ID"):
        storage.delete_run("../other")


def test_failed_object_delete_is_reported() -> None:
    """Do not report cleanup as complete when S3 returns partial errors."""

    class FailedS3(FakeS3):
        def delete_objects(self, **kwargs: object) -> dict[str, object]:
            """Return a partial deletion error.

            Returns:
                A deletion response with one failed object.
            """
            self.calls.append(("failed-delete", kwargs))
            return {"Errors": [{"Key": "runs/a1/result.tar.gz"}]}

    with pytest.raises(SubmissionRuntimeError, match="Could not delete objects"):
        RunStorage(FailedS3(), "private").delete_run("a1")


def test_download_rejects_path_like_run_id_before_creating_directories(tmp_path: Path) -> None:
    """Validate the run ID before using it as a local path component."""
    # GIVEN a run ID that would escape the selected output directory
    output = tmp_path / "results"

    # WHEN the download starts
    with pytest.raises(SubmissionError, match="Run ID"):
        download_run_result_from_storage(
            RunStorage(FakeS3(), "private"),
            "../escaped/run",
            output,
            delete_after_download=False,
        )

    # THEN no path outside the selected output directory is created
    assert not (tmp_path / "escaped").exists()

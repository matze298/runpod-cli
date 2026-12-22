"""Private object storage for detached run records and result archives."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError

if TYPE_CHECKING:
    from pathlib import Path

RUN_PREFIX = "runs/"


@dataclass(frozen=True, slots=True)
class DatasetObject:
    """One fixed object selected for a dataset transfer."""

    key: str
    relative_path: str
    size: int
    etag: str


class RunStorage:
    """Store and retrieve run objects through an S3-compatible client."""

    def __init__(self, client: object, bucket: str) -> None:
        """Use a boto3-compatible S3 client."""
        self.client = cast("Any", client)
        self.bucket = bucket

    def put(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> None:
        """Write one object beneath the controlled run prefix.

        Raises:
            SubmissionRuntimeError: The object could not be uploaded.
        """
        self._validate_key(key)
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)  # type: ignore[attr-defined]
        except Exception as error:
            message = f"Could not store run object {key}."
            raise SubmissionRuntimeError(message) from error

    def get(self, key: str) -> bytes:
        """Read an object into memory.

        Returns:
            The object bytes.

        Raises:
            SubmissionRuntimeError: The object could not be read.
        """
        self._validate_key(key)
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)  # type: ignore[attr-defined]
            data = response["Body"].read()
        except Exception as error:
            message = f"Could not read run object {key}."
            raise SubmissionRuntimeError(message) from error
        if not isinstance(data, bytes):
            message = f"Run object {key} did not return bytes."
            raise SubmissionRuntimeError(message)
        return data

    def download_to(self, key: str, destination: Path) -> None:
        """Stream one object to a local file instead of buffering it in memory.

        Raises:
            SubmissionRuntimeError: The object download failed.
        """
        self._validate_key(key)
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)  # type: ignore[attr-defined]
            with destination.open("wb") as stream:
                for chunk in response["Body"].iter_chunks(chunk_size=1024 * 1024):
                    if chunk:
                        stream.write(chunk)
        except Exception as error:
            message = f"Could not download run object {key}."
            raise SubmissionRuntimeError(message) from error

    def exists(self, key: str) -> bool:
        """Return whether an exact run object exists.

        Raises:
            SubmissionRuntimeError: The object existence check failed.
        """
        self._validate_key(key)
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)  # type: ignore[attr-defined]
        except Exception as error:
            response = getattr(error, "response", {})
            code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            message = f"Could not check run object {key}."
            raise SubmissionRuntimeError(message) from error
        return True

    def presign(self, key: str, *, operation: str, expires_seconds: int) -> str:
        """Create a time-limited URL for one exact object operation.

        Returns:
            A presigned URL that grants access to the exact key and operation.

        Raises:
            SubmissionRuntimeError: URL signing failed.
        """
        self._validate_key(key)
        try:
            return str(
                self.client.generate_presigned_url(  # type: ignore[attr-defined]
                    operation,
                    Params={"Bucket": self.bucket, "Key": key},
                    ExpiresIn=expires_seconds,
                )
            )
        except Exception as error:
            message = f"Could not create temporary access for run object {key}."
            raise SubmissionRuntimeError(message) from error

    def select_dataset(self, selector: str, allowed_prefix: str) -> list[DatasetObject]:  # ruff: ignore[complex-structure] - exact and prefix selections share boundary validation.
        """Resolve an exact object or all objects under a trailing-slash prefix.

        Returns:
            Objects with paths relative to the selected dataset root.

        Raises:
            SubmissionError: Selection is empty or escapes the allowed prefix.
            SubmissionRuntimeError: R2 metadata cannot be read.
        """
        if (
            not allowed_prefix
            or not allowed_prefix.endswith("/")
            or allowed_prefix.startswith(RUN_PREFIX)
            or ".." in allowed_prefix.split("/")
            or selector.startswith("/")
        ):
            msg = "R2_DATASET_PREFIX must end in / and dataset keys must be relative."
            raise SubmissionError(msg)
        if ".." in selector.split("/") or selector.startswith("runs/") or "\\" in selector:
            msg = "Dataset selection must stay within R2_DATASET_PREFIX and outside runs/."
            raise SubmissionError(msg)
        key = allowed_prefix + selector
        if not key.startswith(allowed_prefix) or key.startswith(RUN_PREFIX):
            msg = "Dataset selection must stay within R2_DATASET_PREFIX and outside runs/."
            raise SubmissionError(msg)
        try:  # ruff: ignore[too-many-statements-in-try-clause] - listing or HEAD metadata errors become one sanitized input error.
            if selector.endswith("/"):
                paginator = self.client.get_paginator("list_objects_v2")  # type: ignore[attr-defined]
                pages = paginator.paginate(Bucket=self.bucket, Prefix=key)
                objects = [
                    item
                    for page in pages
                    for item in page.get("Contents", [])
                    if item.get("Key") != key and not str(item.get("Key", "")).endswith("/")
                ]
            else:
                head = self.client.head_object(Bucket=self.bucket, Key=key)  # type: ignore[attr-defined]
                objects = [{"Key": key, "Size": head.get("ContentLength"), "ETag": head.get("ETag")}]
        except Exception as error:
            message = "Could not inspect selected R2 dataset."
            raise SubmissionRuntimeError(message) from error
        if not objects:
            msg = "Dataset selection did not match any files."
            raise SubmissionError(msg)
        result: list[DatasetObject] = []
        relative_prefix = key if selector.endswith("/") else allowed_prefix
        for item in objects:
            object_key = item.get("Key")
            size = item.get("Size")
            etag = item.get("ETag")
            if (
                not isinstance(object_key, str)
                or not object_key.startswith(allowed_prefix)
                or object_key.startswith(RUN_PREFIX)
            ):
                msg = "Selected R2 object escaped R2_DATASET_PREFIX."
                raise SubmissionError(msg)
            relative = object_key[len(relative_prefix) :]
            path_parts = relative.split("/")
            invalid_path = (
                not relative
                or relative.startswith("/")
                or ".." in path_parts
                or "." in path_parts
                or "" in path_parts
                or "\\" in relative
            )
            if invalid_path:
                msg = "Selected R2 object has an unsafe relative path."
                raise SubmissionError(msg)
            if not isinstance(size, int) or size < 0 or not isinstance(etag, str):
                msg = "Selected R2 object is missing size or ETag metadata."
                raise SubmissionError(msg)
            result.append(DatasetObject(object_key, relative, size, etag))
        return sorted(result, key=lambda value: value.relative_path)

    def presign_dataset(self, key: str, *, expires_seconds: int) -> str:
        """Create a temporary GET URL for a previously validated dataset key.

        Returns:
            A URL scoped to one object and GET operation.

        Raises:
            SubmissionRuntimeError: URL signing failed.
        """
        try:
            return str(
                self.client.generate_presigned_url(  # type: ignore[attr-defined]
                    "get_object",
                    Params={"Bucket": self.bucket, "Key": key},
                    ExpiresIn=expires_seconds,
                )
            )
        except Exception as error:
            message = "Could not create temporary access for selected dataset object."
            raise SubmissionRuntimeError(message) from error

    def delete_run(self, run_id: str) -> int:
        """Delete every object under one validated run ID, following pagination.

        Returns:
            The number of objects deleted.

        Raises:
            SubmissionRuntimeError: Listing or deleting any object failed.
        """
        prefix = self.run_prefix(run_id)
        removed = 0
        try:
            paginator = self.client.get_paginator("list_objects_v2")  # type: ignore[attr-defined]
            pages = paginator.paginate(Bucket=self.bucket, Prefix=prefix)
            for page in pages:
                removed += self._delete_page(page, prefix)
        except Exception as error:
            message = f"Could not delete objects under {prefix}."
            raise SubmissionRuntimeError(message) from error
        return removed

    def list_request_keys(self) -> list[str]:
        """List request record keys used to discover runs.

        Returns:
            Object keys ending in `/request.json` under `runs/`.

        Raises:
            SubmissionRuntimeError: The object listing failed.
        """
        try:
            paginator = self.client.get_paginator("list_objects_v2")  # type: ignore[attr-defined]
            keys: list[str] = []
            for page in paginator.paginate(Bucket=self.bucket, Prefix=RUN_PREFIX):
                contents = page.get("Contents", [])
                if isinstance(contents, list):
                    keys.extend(
                        item["Key"]
                        for item in contents
                        if isinstance(item, dict)
                        and isinstance(item.get("Key"), str)
                        and str(item["Key"]).endswith("/request.json")
                    )
        except Exception as error:
            message = "Could not list detached run records."
            raise SubmissionRuntimeError(message) from error
        else:
            return keys

    def _delete_page(self, page: dict[str, object], prefix: str) -> int:
        """Delete listed objects and reject partial page failures.

        Returns:
            The number of objects deleted from the page.

        Raises:
            SubmissionRuntimeError: S3 returns partial deletion errors.
        """
        raw_objects = page.get("Contents", [])
        page_items = raw_objects if isinstance(raw_objects, list) else []
        objects = [{"Key": item["Key"]} for item in page_items if isinstance(item, dict) and "Key" in item]
        if not objects:
            return 0
        result = self.client.delete_objects(  # type: ignore[attr-defined]
            Bucket=self.bucket, Delete={"Objects": objects, "Quiet": True}
        )
        if result.get("Errors", []):
            message = f"Could not delete all objects under {prefix}."
            raise SubmissionRuntimeError(message)
        return len(objects)

    @staticmethod
    def run_prefix(run_id: str) -> str:
        """Return a safe exact run prefix.

        Raises:
            SubmissionError: The run ID is invalid.
        """
        if not run_id or any(char not in "0123456789abcdef-" for char in run_id.lower()):
            message = "Run ID must contain only hexadecimal digits and hyphens."
            raise SubmissionError(message)
        return f"{RUN_PREFIX}{run_id}/"

    @staticmethod
    def _validate_key(key: str) -> None:
        """Reject keys outside the per-run namespace.

        Raises:
            SubmissionError: The key escapes the run prefix.
        """
        if not key.startswith(RUN_PREFIX) or ".." in key.split("/"):
            message = "Object key must remain beneath the runs/ prefix."
            raise SubmissionError(message)

"""Private object storage for detached run records and result archives."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Protocol, cast

import boto3

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path


class _S3Body(Protocol):
    """Methods used from boto3's streamed response body."""

    def read(self) -> bytes: ...

    def iter_chunks(self, *, chunk_size: int) -> Iterable[bytes]: ...


class _S3Paginator(Protocol):
    """The paginated S3 listing interface used by this module."""

    def paginate(self, **kwargs: object) -> Iterable[dict[str, object]]: ...


class _S3Client(Protocol):
    """Small subset of the boto3 S3 client used for detached runs."""

    def put_object(self, **kwargs: object) -> object: ...

    def get_object(self, **kwargs: object) -> dict[str, object]: ...

    def head_object(self, **kwargs: object) -> object: ...

    def generate_presigned_url(self, operation: str, **kwargs: object) -> str: ...

    def get_paginator(self, operation: str) -> _S3Paginator: ...

    def delete_objects(self, **kwargs: object) -> dict[str, object]: ...


RUN_PREFIX = "runs/"


class RunStorage:
    """Store and retrieve each run under its exact R2 prefix."""

    def __init__(self, client: object, bucket: str) -> None:
        """Use a boto3-compatible S3 client."""
        self.client = cast("_S3Client", client)
        self.bucket = bucket

    @classmethod
    def from_environment(cls, environment: dict[str, str] | None = None) -> RunStorage:
        """Configure an R2 client from the documented environment variables.

        Returns:
            A connected S3-compatible client wrapper.

        Raises:
            SubmissionError: Required R2 settings are missing.
        """
        env = os.environ if environment is None else environment
        account_id = env.get("R2_ACCOUNT_ID", "").strip()
        access_key = env.get("R2_ACCESS_KEY_ID", "").strip()
        secret_key = env.get("R2_SECRET_ACCESS_KEY", "").strip()
        bucket = env.get("R2_BUCKET", "").strip()
        if not all((account_id, access_key, secret_key, bucket)):
            message = "Set R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY and R2_BUCKET."
            raise SubmissionError(message)
        client = boto3.client(
            "s3",
            endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name="auto",
        )
        return cls(client, bucket)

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
            data = cast("_S3Body", response["Body"]).read()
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
                for chunk in cast("_S3Body", response["Body"]).iter_chunks(chunk_size=1024 * 1024):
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

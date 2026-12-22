"""Prepare private R2 dataset transfers for one Runpod workload."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from runpod_cli.errors import SubmissionInputError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from runpod_cli.storage.backend import RunStorage


@dataclass(frozen=True, slots=True)
class R2Dataset:
    """One experiment's optional R2 dataset selection."""

    selector: str
    prefix: str

    @classmethod
    def from_environment(cls, selector: str, environment: Mapping[str, str]) -> R2Dataset:
        """Build a selection scoped to the configured dataset prefix.

        Returns:
            The R2 dataset selection.

        Raises:
            SubmissionInputError: The prefix or selector is invalid.
        """
        prefix = environment.get("R2_DATASET_PREFIX", "").strip().rstrip("/")
        if not prefix:
            msg = "Set R2_DATASET_PREFIX to access a private R2 dataset."
            raise SubmissionInputError(msg)
        invalid_prefix = (
            prefix == "runs"
            or prefix.startswith("runs/")
            or PurePosixPath(prefix).is_absolute()
            or ".." in PurePosixPath(prefix).parts
        )
        invalid_selector = PurePosixPath(selector).is_absolute() or ".." in PurePosixPath(selector).parts
        if invalid_prefix or invalid_selector:
            msg = "Dataset selection must stay within R2_DATASET_PREFIX and outside runs/."
            raise SubmissionInputError(msg)
        return cls(selector, f"{prefix}/")

    def create_manifest_url(self, storage: RunStorage, run_id: str, expires_seconds: int) -> str:
        """Store and presign the selected object URLs for the Pod.

        Returns:
            A temporary URL for the transfer manifest.

        Raises:
            SubmissionInputError: The selected prefix contains no files.
        """
        key = self.prefix + self.selector
        if self.selector.endswith("/"):
            paginator = storage.client.get_paginator("list_objects_v2")
            objects = [
                item["Key"]
                for page in paginator.paginate(Bucket=storage.bucket, Prefix=key)
                for item in page.get("Contents", [])
                if not item["Key"].endswith("/")
            ]
            relative_prefix = key
            if not objects:
                msg = "Dataset selection did not match any files."
                raise SubmissionInputError(msg)
        else:
            storage.client.head_object(Bucket=storage.bucket, Key=key)
            objects = [key]
            relative_prefix = self.prefix

        manifest = [
            {
                "url": storage.client.generate_presigned_url(
                    "get_object",
                    Params={"Bucket": storage.bucket, "Key": object_key},
                    ExpiresIn=expires_seconds,
                ),
                "path": object_key[len(relative_prefix) :],
            }
            for object_key in objects
        ]
        manifest_key = f"{storage.run_prefix(run_id)}dataset.json"
        storage.put(manifest_key, json.dumps(manifest).encode(), content_type="application/json")
        return str(
            storage.client.generate_presigned_url(
                "get_object",
                Params={"Bucket": storage.bucket, "Key": manifest_key},
                ExpiresIn=expires_seconds,
            )
        )

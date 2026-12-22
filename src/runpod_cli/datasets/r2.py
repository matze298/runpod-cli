"""Prepare private R2 dataset transfers for one Runpod workload."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from runpod_cli.datasets.base import DatasetPlan, DatasetProvider
from runpod_cli.errors import SubmissionInputError

if TYPE_CHECKING:
    from runpod_cli.experiments import DatasetSettings
    from runpod_cli.storage.provider import StorageProvider

POD_DATASET_ROOT = "/runpod-datasets"


@dataclass(frozen=True, slots=True)
class R2Dataset(DatasetProvider):
    """One experiment's optional R2 dataset selection."""

    selector: str
    prefix: str
    storage: StorageProvider

    @classmethod
    def from_settings(cls, settings: DatasetSettings, storage: StorageProvider) -> R2Dataset:
        """Build R2 input handling from its independent settings.

        Returns:
            The configured R2 dataset provider.
        """
        prefix = settings.prefix.strip().rstrip("/")
        return cls(settings.selector, f"{prefix}/", storage)

    def prepare_for_run(self, run_id: str, expires_seconds: int, run_storage: StorageProvider) -> DatasetPlan:
        """Create the signed transfer manifest and Pod dataset path.

        Returns:
            Provider-neutral settings for making the data available to the Pod.

        Raises:
            SubmissionInputError: The selected prefix contains no files.
        """
        key = self.prefix + self.selector
        if self.selector.endswith("/"):
            objects = [object_key for object_key in self.storage.list_keys(key) if not object_key.endswith("/")]
            relative_prefix = key
            if not objects:
                msg = "Dataset selection did not match any files."
                raise SubmissionInputError(msg)
        else:
            if not self.storage.exists(key):
                msg = "Dataset selection did not match a file."
                raise SubmissionInputError(msg)
            objects = [key]
            relative_prefix = self.prefix

        manifest = [
            {
                "url": self.storage.presign(object_key, operation="get_object", expires_seconds=expires_seconds),
                "path": object_key[len(relative_prefix) :],
            }
            for object_key in objects
        ]
        manifest_key = f"{run_storage.run_prefix(run_id)}dataset.json"
        run_storage.put(manifest_key, json.dumps(manifest).encode(), content_type="application/json")
        manifest_url = run_storage.presign(manifest_key, operation="get_object", expires_seconds=expires_seconds)
        return DatasetPlan(f"{POD_DATASET_ROOT}/{run_id}", manifest_url)

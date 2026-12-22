"""Build configured dataset providers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from runpod_cli.datasets.r2 import R2Dataset
from runpod_cli.storage.r2 import R2Storage

if TYPE_CHECKING:
    from runpod_cli.datasets.base import DatasetProvider
    from runpod_cli.experiments import DatasetSettings


def create_dataset_provider(settings: DatasetSettings, environment: dict[str, str]) -> DatasetProvider:
    """Resolve one dataset config to its provider.

    Returns:
        The selected dataset provider.
    """
    bucket = settings.bucket or environment.get("R2_DATASET_BUCKET") or environment.get("R2_BUCKET")
    storage = R2Storage.from_environment(environment, bucket=bucket, bucket_environment="R2_DATASET_BUCKET")
    return R2Dataset.from_settings(settings, storage)

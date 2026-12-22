"""Build configured storage providers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from runpod_cli.storage.r2 import R2Storage

if TYPE_CHECKING:
    from runpod_cli.storage.provider import StorageProvider
    from runpod_cli.storage.settings import OutputStorageSettings


def create_storage_provider(settings: OutputStorageSettings, environment: dict[str, str]) -> StorageProvider:
    """Resolve one output storage config to its provider.

    Returns:
        The selected object-storage provider.
    """
    bucket = settings.bucket or environment.get("R2_OUTPUT_BUCKET") or environment.get("R2_BUCKET")
    return R2Storage.from_environment(environment, bucket=bucket)

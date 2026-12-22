"""Provider-neutral dataset setup for one workload."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from runpod_cli.storage.provider import StorageProvider


@dataclass(frozen=True, slots=True)
class DatasetPlan:
    """Describe how the Pod makes a selected dataset available."""

    pod_path: str
    manifest_url: str | None = None


class DatasetProvider(ABC):
    """Prepare data access for a workload without prescribing its source."""

    @abstractmethod
    def prepare_for_run(self, run_id: str, expires_seconds: int, run_storage: StorageProvider) -> DatasetPlan:
        """Prepare a provider-specific dataset plan for the Pod."""

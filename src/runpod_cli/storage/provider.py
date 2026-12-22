"""Provider-neutral object storage operations used by run workflows."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


class StorageProvider(ABC):
    """Object operations shared by dataset and run-output workflows."""

    @abstractmethod
    def put(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> None:
        """Write one object."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """Read one object into memory."""

    @abstractmethod
    def download_to(self, key: str, destination: Path) -> None:
        """Stream one object to a local file."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Check whether an object exists."""

    @abstractmethod
    def presign(self, key: str, *, operation: str, expires_seconds: int) -> str:
        """Create a temporary URL for one object operation."""

    @abstractmethod
    def list_keys(self, prefix: str) -> list[str]:
        """List object keys beneath a prefix."""

    @abstractmethod
    def delete_run(self, run_id: str) -> int:
        """Delete all objects for one run."""

    @abstractmethod
    def list_request_keys(self) -> list[str]:
        """List stored run request records."""

    @staticmethod
    @abstractmethod
    def run_prefix(run_id: str) -> str:
        """Return the storage prefix for a run."""

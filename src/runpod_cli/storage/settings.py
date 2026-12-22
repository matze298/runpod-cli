"""Independent configuration for durable run-output storage."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, StringConstraints

if TYPE_CHECKING:
    from collections.abc import Mapping


class OutputStorageSettings(BaseModel):
    """Provider and bucket settings for durable run outputs."""

    provider: Literal["r2"] = "r2"
    bucket: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None = None

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> OutputStorageSettings:
        """Resolve output provider and bucket settings.

        Returns:
            The independent output storage settings.
        """
        return cls.model_validate(
            {
                "provider": environment.get("RUNPOD_OUTPUT_STORAGE_PROVIDER", "r2"),
                "bucket": environment.get("R2_OUTPUT_BUCKET") or environment.get("R2_BUCKET"),
            }
        )

"""Runpod API credential loading and HTTP authorization headers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from runpod_cli.errors import SubmissionInputError

if TYPE_CHECKING:
    from collections.abc import Mapping


def resolve_api_key(environment: Mapping[str, str]) -> str:
    """Return the configured Runpod key.

    Raises:
        SubmissionInputError: No API key is configured.
    """
    api_key = environment.get("RUNPOD_API_KEY", "").strip()
    if not api_key:
        message = "Set RUNPOD_API_KEY before submitting a Pod."
        raise SubmissionInputError(message)
    return api_key


def bearer_headers(api_key: str, extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build authenticated headers for Runpod REST requests.

    Returns:
        Bearer authorization with any endpoint-specific headers.
    """
    return {"Authorization": f"Bearer {api_key}", **(extra or {})}

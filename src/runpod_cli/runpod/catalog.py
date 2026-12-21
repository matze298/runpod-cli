"""Read-only Runpod REST v2 catalog adapter."""

from enum import StrEnum
from typing import cast

import httpx

from runpod_cli.errors import SubmissionRuntimeError
from runpod_cli.runpod.auth import bearer_headers


class ResourceKind(StrEnum):
    """Resource categories supported by the catalog."""

    GPU = "gpu"
    CPU = "cpu"
    ALL = "all"


class Cloud(StrEnum):
    """GPU cloud placement."""

    SECURE = "secure"
    COMMUNITY = "community"


class RunpodCatalog:
    """Fetch resource records without provisioning Pods."""

    def __init__(self, client: httpx.Client, api_key: str) -> None:
        """Use an injected HTTP client and a catalog-scoped key."""
        self.client = client
        self.api_key = api_key

    def list_resources(
        self,
        kind: ResourceKind,
        *,
        cloud: Cloud = Cloud.SECURE,
        vcpus: int = 2,
        count: int = 1,
        include_unavailable: bool = False,
    ) -> dict[str, list[dict[str, object]]]:
        """Return selected Pod catalog records, excluding explicitly unavailable stock by default.

        Returns:
            GPU and/or CPU records keyed by their plural resource category.

        Raises:
            SubmissionRuntimeError: The catalog could not be fetched or decoded.
        """
        result = {}
        for category in ("gpus", "cpus"):
            if kind != ResourceKind.ALL and category != f"{kind}s":
                continue
            params = {"include": "AVAILABILITY", "product": "POD"}
            if category == "gpus":
                params.update(cloud=cloud.upper(), count=str(count))
            else:
                params["vcpuCount"] = str(vcpus)
            try:
                response = self.client.get(
                    f"https://api.runpod.io/v2/catalog/{category}",
                    headers=bearer_headers(self.api_key),
                    params=params,
                )
                response.raise_for_status()
                payload: object = response.json()
            except httpx.HTTPStatusError as error:
                message = (
                    f"Runpod catalog request failed (HTTP {error.response.status_code}). Check catalog:read access."
                )
                raise SubmissionRuntimeError(message) from error
            except (httpx.RequestError, ValueError) as error:
                message = "Could not read the Runpod resource catalog."
                raise SubmissionRuntimeError(message) from error
            data = cast("dict[str, object]", payload) if isinstance(payload, dict) else {}
            entries = data.get(category)
            if not isinstance(entries, list):
                message = f"Unexpected Runpod catalog response for {category}."
                raise SubmissionRuntimeError(message)
            records = cast("list[object]", entries)
            if not all(isinstance(record, dict) and isinstance(record.get("id"), str) for record in records):
                message = f"Invalid resource records in Runpod catalog for {category}."
                raise SubmissionRuntimeError(message)
            result[category] = [
                record
                for record in cast("list[dict[str, object]]", records)
                if include_unavailable or record.get("availability") != "NONE"
            ]
        return result

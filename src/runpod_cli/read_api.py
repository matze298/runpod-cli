"""Read-only Runpod REST v2 operations."""

from typing import cast

import httpx

from runpod_cli.errors import SubmissionRuntimeError


class RunpodReadAPI:
    """Fetch account metadata without any write operations."""

    def __init__(self, client: httpx.Client, api_key: str) -> None:
        """Use an injected HTTP client and API key."""
        self.client = client
        self.api_key = api_key

    def get(self, path: str, *, scope: str, params: dict[str, str] | None = None) -> dict[str, object]:
        """Get a JSON object without reporting credentials or response bodies.

        Returns:
            The decoded JSON object.

        Raises:
            SubmissionRuntimeError: The request failed or returned invalid JSON.
        """
        try:
            response = self.client.get(
                f"https://api.runpod.io/v2/{path}",
                headers={"Authorization": f"Bearer {self.api_key}"},
                params=params,
            )
            response.raise_for_status()
            payload: object = response.json()
        except httpx.HTTPStatusError as error:
            message = f"Runpod request failed (HTTP {error.response.status_code}). Check {scope} access."
            raise SubmissionRuntimeError(message) from error
        except (httpx.RequestError, ValueError) as error:
            message = "Could not read Runpod API response."
            raise SubmissionRuntimeError(message) from error
        if not isinstance(payload, dict):
            message = "Unexpected Runpod API response."
            raise SubmissionRuntimeError(message)
        return cast("dict[str, object]", payload)

    def list_pods(self) -> list[dict[str, object]]:
        """List safe Pod metadata, following all pagination cursors.

        Returns:
            Pod metadata without secret-bearing environment or connection fields.

        Raises:
            SubmissionRuntimeError: Invalid Pod records or pagination.
        """
        result: list[dict[str, object]] = []
        params: dict[str, str] = {}
        cursors: set[str] = set()
        while True:
            data = self.get("pods", scope="pods:read", params=params)
            records = data.get("pods")
            pagination = data.get("pagination")
            if not isinstance(records, list) or not isinstance(pagination, dict):
                message = "Unexpected Runpod Pod list response."
                raise SubmissionRuntimeError(message)
            for record in cast("list[object]", records):
                if not isinstance(record, dict) or not isinstance(record.get("id"), str):
                    message = "Invalid Runpod Pod record."
                    raise SubmissionRuntimeError(message)
                pod = cast("dict[str, object]", record)
                gpu = pod.get("gpu")
                cpu = pod.get("cpu")
                compute = gpu if isinstance(gpu, dict) else cpu
                safe = {key: pod.get(key) for key in ("id", "name", "status", "cloud", "dataCenterId", "cost")}
                safe["compute"] = compute.get("id") if isinstance(compute, dict) else None
                result.append(safe)
            page = cast("dict[str, object]", pagination)
            if page.get("hasNextPage") is False:
                return result
            cursor = page.get("nextCursor")
            if page.get("hasNextPage") is not True or not isinstance(cursor, str) or not cursor or cursor in cursors:
                message = "Invalid Runpod Pod pagination cursor."
                raise SubmissionRuntimeError(message)
            cursors.add(cursor)
            params["cursor"] = cursor

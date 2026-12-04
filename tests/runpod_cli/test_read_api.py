"""Tests for paginated read-only Pod discovery."""

import httpx

from runpod_cli.read_api import RunpodReadAPI


def test_pod_listing_paginates_and_omits_secrets() -> None:
    """Read each page and return only safe metadata."""
    # GIVEN two pages of Pod metadata containing private environment variables
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        last = request.url.params.get("cursor") == "page-2"
        return httpx.Response(
            200,
            json={
                "pods": [{"id": "second" if last else "first", "status": "RUNNING", "env": {"TOKEN": "secret"}}],
                "pagination": {"hasNextPage": not last, "nextCursor": None if last else "page-2"},
            },
        )

    # WHEN listing Pods
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        records = RunpodReadAPI(client, "test-key").list_pods()

    # THEN both pages are read without revealing container configuration
    assert [row["id"] for row in records] == ["first", "second"]  # ruff: ignore[assert] - pytest expectation.
    assert all("env" not in row for row in records)  # ruff: ignore[assert] - pytest expectation.
    assert all(request.method == "GET" for request in requests)  # ruff: ignore[assert] - pytest expectation.

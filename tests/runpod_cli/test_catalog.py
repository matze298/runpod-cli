"""Read-only resource discovery tests with synthetic API responses."""

import httpx
import pytest

from runpod_cli.catalog import Cloud, ResourceKind, RunpodCatalog
from runpod_cli.errors import SubmissionRuntimeError


@pytest.mark.parametrize("include_unavailable", [False, True])
def test_catalog_lists_gpu_and_cpu_stock(*, include_unavailable: bool) -> None:
    """Query the Pod catalog with explicit placement and filter unavailable records."""
    # GIVEN a read-only HTTP transport returning catalog records
    calls: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        category = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(
            200,
            json={category: [{"id": "available", "availability": "HIGH"}, {"id": "sold-out", "availability": "NONE"}]},
        )

    # WHEN requesting both compute categories
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        records = RunpodCatalog(client, "test-key").list_resources(
            ResourceKind.ALL, cloud=Cloud.COMMUNITY, vcpus=8, count=2, include_unavailable=include_unavailable
        )

    # THEN only GET requests are made and the availability filters reach Runpod
    assert [request.method for request in calls] == ["GET", "GET"]  # ruff: ignore[assert] - pytest expectation.
    assert calls[0].url.params["cloud"] == "COMMUNITY"  # ruff: ignore[assert] - pytest expectation.
    assert calls[0].url.params["count"] == "2"  # ruff: ignore[assert] - pytest expectation.
    assert calls[1].url.params["vcpuCount"] == "8"  # ruff: ignore[assert] - pytest expectation.
    assert all(request.url.params["product"] == "POD" for request in calls)  # ruff: ignore[assert]
    assert all(request.headers["Authorization"] == "Bearer test-key" for request in calls)  # ruff: ignore[assert]
    expected = ["available", "sold-out"] if include_unavailable else ["available"]
    assert [row["id"] for row in records["gpus"]] == expected  # ruff: ignore[assert] - pytest expectation.
    assert [row["id"] for row in records["cpus"]] == expected  # ruff: ignore[assert] - pytest expectation.


def test_catalog_reports_access_failure() -> None:
    """Reject unauthorized requests without leaking credentials."""
    # GIVEN a server that denies catalog access
    # WHEN requesting GPU resources
    with (
        httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(403))) as client,
        pytest.raises(SubmissionRuntimeError, match="catalog:read"),
    ):
        RunpodCatalog(client, "test-key").list_resources(ResourceKind.GPU)

    # THEN the exception provides the necessary API scope.

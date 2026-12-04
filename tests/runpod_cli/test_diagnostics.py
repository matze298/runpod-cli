"""Tests for read-only configuration diagnostics."""

from pathlib import Path

import httpx
import pytest

from runpod_cli.diagnostics import check_configuration


def test_doctor_checks_remote_configuration(tmp_path: Path) -> None:
    """Check all configured read-only endpoints without exposing credentials."""
    # GIVEN a configured project and synthetic API responses
    (tmp_path / "pyproject.toml").touch()
    env = {
        "RUNPOD_API_KEY": "test-key",
        "RUNPOD_IMAGE": "example@sha256:" + "a" * 64,
        "RUNPOD_TEMPLATE_ID": "template-1",
        "RUNPOD_GPU_TYPE": "gpu-1",
    }
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        payloads = {
            "/v2/pods": {"pods": [], "pagination": {"hasNextPage": False, "nextCursor": None}},
            "/v2/catalog/gpus": {"gpus": [{"id": "gpu-1"}]},
            "/v2/account/ssh-keys": {"keys": ["public-key"]},
            "/v2/templates/template-1": {"id": "template-1"},
        }
        return httpx.Response(200, json=payloads[request.url.path])

    # WHEN checking configuration
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        checks = check_configuration(tmp_path, env, client)

    # THEN all remote checks pass using GET only
    assert checks["Pod access"] is None  # ruff: ignore[assert] - pytest expectation.
    assert checks["Compute type"] is None  # ruff: ignore[assert] - configured GPU is valid.
    assert checks["GPU catalog"] is None  # ruff: ignore[assert] - pytest expectation.
    assert checks["SSH public key"] is None  # ruff: ignore[assert] - pytest expectation.
    assert checks["Template access"] is None  # ruff: ignore[assert] - pytest expectation.
    assert calls == ["GET"] * 4  # ruff: ignore[assert] - pytest expectation.


def test_doctor_checks_cpu_selection_and_catalog(tmp_path: Path) -> None:
    """Validate configured CPU instance IDs against the CPU catalog."""
    (tmp_path / "pyproject.toml").touch()
    env = {
        "RUNPOD_API_KEY": "test-key",
        "RUNPOD_IMAGE": "example@sha256:" + "a" * 64,
        "RUNPOD_TEMPLATE_ID": "template-1",
        "RUNPOD_CPU_TYPE_ID": "cpu3g-4-16",
    }
    paths: list[str] = []
    catalog_vcpus: list[str | None] = []

    def respond(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/v2/catalog/cpus":
            catalog_vcpus.append(request.url.params.get("vcpuCount"))
        payloads = {
            "/v2/pods": {"pods": [], "pagination": {"hasNextPage": False, "nextCursor": None}},
            "/v2/catalog/cpus": {"cpus": [{"id": "cpu3g"}]},
            "/v2/account/ssh-keys": {"keys": ["public-key"]},
            "/v2/templates/template-1": {"id": "template-1"},
        }
        return httpx.Response(200, json=payloads[request.url.path])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        checks = check_configuration(tmp_path, env, client)

    assert checks["Compute type"] is None  # ruff: ignore[assert] - CPU selector is valid.
    assert checks["CPU catalog"] is None  # ruff: ignore[assert] - selected CPU is present.
    assert "/v2/catalog/cpus" in paths  # ruff: ignore[assert] - CPU catalog queried.
    assert "/v2/catalog/gpus" not in paths  # ruff: ignore[assert] - GPU catalog not needed.
    assert catalog_vcpus == ["4"]  # ruff: ignore[assert] - query matches CPU instance tier.


@pytest.mark.parametrize(
    ("gpu_type", "cpu_type", "message"),
    [
        ("", "", "Exactly one"),
        ("gpu-1", "cpu3g-4-16", "Exactly one"),
    ],
)
def test_doctor_reports_missing_or_conflicting_resource_selectors(
    tmp_path: Path, gpu_type: str, cpu_type: str, message: str
) -> None:
    """Report incomplete or conflicting resource selection without API access."""
    (tmp_path / "pyproject.toml").touch()
    checks = check_configuration(
        tmp_path,
        {
            "RUNPOD_API_KEY": "",
            "RUNPOD_IMAGE": "example@sha256:" + "a" * 64,
            "RUNPOD_TEMPLATE_ID": "template-1",
            "RUNPOD_GPU_TYPE": gpu_type,
            "RUNPOD_CPU_TYPE_ID": cpu_type,
        },
        httpx.Client(),
    )

    assert message in (checks["Compute type"] or "")  # ruff: ignore[assert] - expected diagnostic.

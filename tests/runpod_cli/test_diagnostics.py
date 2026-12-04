"""Tests for read-only configuration diagnostics."""

from pathlib import Path

import httpx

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
    assert checks["GPU catalog"] is None  # ruff: ignore[assert] - pytest expectation.
    assert checks["SSH public key"] is None  # ruff: ignore[assert] - pytest expectation.
    assert checks["Template access"] is None  # ruff: ignore[assert] - pytest expectation.
    assert calls == ["GET"] * 4  # ruff: ignore[assert] - pytest expectation.

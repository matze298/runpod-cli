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
        "RUNPOD_GPU_TYPE": "gpu-1",
        "R2_ACCOUNT_ID": "account",
        "R2_ACCESS_KEY_ID": "access",
        "R2_SECRET_ACCESS_KEY": "secret",
        "R2_BUCKET": "private",
    }
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        payloads = {
            "/v2/pods": {"pods": [], "pagination": {"hasNextPage": False, "nextCursor": None}},
            "/v2/catalog/gpus": {"gpus": [{"id": "gpu-1"}]},
        }
        return httpx.Response(200, json=payloads[request.url.path])

    # WHEN checking configuration
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        checks = check_configuration(tmp_path, env, client)

    # THEN all remote checks pass using GET only
    assert checks["Pod access"] is None
    assert checks["GPU catalog"] is None
    assert checks["R2 storage"] is None
    assert calls == ["GET"] * 2


def test_doctor_uses_selected_experiment_config(tmp_path: Path) -> None:
    """Diagnostics resolve the same experiment config as submission."""
    # GIVEN a custom experiment config file and an invalid environment fallback
    (tmp_path / "training.yaml").touch()
    (tmp_path / "custom.yaml").write_text(
        "defaults:\n  image: image@sha256:" + "a" * 64 + "\n  gpu: gpu-profile\n"
        "experiments:\n  trial:\n    config: training.yaml\n",
        encoding="utf-8",
    )
    env = {"RUNPOD_CONFIG": "missing.yaml"}

    # WHEN checking a profile with and without the explicit config file
    with httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(500))) as client:
        checks = check_configuration(
            tmp_path, env, client, experiment="trial", experiment_config_path=Path("custom.yaml")
        )
        missing = check_configuration(tmp_path, env, client, experiment="trial")

    # THEN the explicit config file supplies settings and a missing selection is reported
    assert checks["Experiment"] is None
    assert checks["Image"] is None
    assert checks["GPU type"] is None
    assert missing["Experiment"] is not None
    assert "missing.yaml" in missing["Experiment"]

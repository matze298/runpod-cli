"""Validate local submission configuration and read-only Runpod access."""

import shutil
from collections.abc import Mapping
from pathlib import Path

import httpx

from runpod_cli.errors import SubmissionRuntimeError
from runpod_cli.images import is_digest_pinned
from runpod_cli.runpod.catalog import ResourceKind, RunpodCatalog
from runpod_cli.runpod.read_api import RunpodReadAPI


def check_configuration(project_dir: Path, env: Mapping[str, str], client: httpx.Client) -> dict[str, str | None]:
    """Collect diagnostics without provisioning resources or revealing credentials.

    Returns:
        Each check mapped to an error message, or None on success.
    """
    key = env.get("RUNPOD_API_KEY", "").strip()
    gpu = env.get("RUNPOD_GPU_TYPE", "").strip()
    storage_configured = all(
        env.get(key, "").strip() for key in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")
    )
    checks: dict[str, str | None] = {
        "Local uv": None if shutil.which("uv") else "uv not found on PATH",
        "Project": None if (project_dir / "pyproject.toml").is_file() else "Missing pyproject.toml",
        "API key": None if key else "Set RUNPOD_API_KEY",
        "Image": None if is_digest_pinned(env.get("RUNPOD_IMAGE", "")) else "Set digest-pinned RUNPOD_IMAGE",
        "GPU type": None if gpu else "Set RUNPOD_GPU_TYPE",
        "R2 storage": None
        if storage_configured
        else "Set R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY and R2_BUCKET",
    }
    if not key:
        return checks

    api = RunpodReadAPI(client, key)
    try:
        api.list_pods()
    except SubmissionRuntimeError as error:
        checks["Pod access"] = str(error)
    else:
        checks["Pod access"] = None
    try:
        catalog = RunpodCatalog(client, key).list_resources(ResourceKind.GPU, include_unavailable=True)
        checks["GPU catalog"] = None if any(row["id"] == gpu for row in catalog["gpus"]) else "Configured GPU not found"
    except SubmissionRuntimeError as error:
        checks["GPU catalog"] = str(error)
    return checks

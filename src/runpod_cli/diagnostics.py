"""Validate local submission configuration and read-only Runpod access."""

import shutil
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import quote

import httpx

from runpod_cli.catalog import ResourceKind, RunpodCatalog
from runpod_cli.errors import SubmissionRuntimeError
from runpod_cli.read_api import RunpodReadAPI
from runpod_cli.runner import is_digest_pinned


def check_configuration(project_dir: Path, env: Mapping[str, str], client: httpx.Client) -> dict[str, str | None]:
    """Collect diagnostics without provisioning resources or revealing credentials.

    Returns:
        Each check mapped to an error message, or None on success.
    """
    key = env.get("RUNPOD_API_KEY", "").strip()
    template = env.get("RUNPOD_TEMPLATE_ID", "").strip()
    gpu = env.get("RUNPOD_GPU_TYPE", "").strip()
    checks: dict[str, str | None] = {
        "Local uv": None if shutil.which("uv") else "uv not found on PATH",
        "Project": None if (project_dir / "pyproject.toml").is_file() else "Missing pyproject.toml",
        "API key": None if key else "Set RUNPOD_API_KEY",
        "Image": None if is_digest_pinned(env.get("RUNPOD_IMAGE", "")) else "Set digest-pinned RUNPOD_IMAGE",
        "Template ID": None if template else "Set RUNPOD_TEMPLATE_ID",
        "GPU type": None if gpu else "Set RUNPOD_GPU_TYPE",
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
    try:
        keys = api.get("account/ssh-keys", scope="authentication:read").get("keys")
        checks["SSH public key"] = None if isinstance(keys, list) and keys else "No registered SSH public keys"
    except SubmissionRuntimeError as error:
        checks["SSH public key"] = str(error)
    if template:
        try:
            info = api.get(f"templates/{quote(template, safe='')}", scope="templates:read")
            checks["Template access"] = None if info.get("id") == template else "Unexpected template response"
        except SubmissionRuntimeError as error:
            checks["Template access"] = str(error)
    return checks

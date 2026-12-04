"""Validate local submission configuration and read-only Runpod access."""

import shutil
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from urllib.parse import quote

import httpx

from runpod_cli.catalog import ResourceKind, RunpodCatalog
from runpod_cli.errors import SubmissionRuntimeError
from runpod_cli.read_api import RunpodReadAPI
from runpod_cli.runner import is_digest_pinned


def _compute_catalog_check(client: httpx.Client, key: str, gpu: str, cpu: str) -> tuple[str, str | None]:
    kind = ResourceKind.GPU if gpu else ResourceKind.CPU
    vcpus = 2
    resource = gpu
    if cpu:
        parts = cpu.rsplit("-", 2)
        resource = parts[0]
        with suppress(IndexError, ValueError):
            vcpus = int(parts[1])
    label = "GPU catalog" if gpu else "CPU catalog"
    try:
        catalog = RunpodCatalog(client, key).list_resources(kind, vcpus=vcpus, include_unavailable=True)
    except SubmissionRuntimeError as error:
        return label, str(error)
    category = "gpus" if gpu else "cpus"
    message = None if any(row["id"] == resource for row in catalog[category]) else f"Configured {kind} not found"
    return label, message


def check_configuration(project_dir: Path, env: Mapping[str, str], client: httpx.Client) -> dict[str, str | None]:
    """Collect diagnostics without provisioning resources or revealing credentials.

    Returns:
        Each check mapped to an error message, or None on success.
    """
    key = env.get("RUNPOD_API_KEY", "").strip()
    template = env.get("RUNPOD_TEMPLATE_ID", "").strip()
    gpu = env.get("RUNPOD_GPU_TYPE", "").strip()
    cpu = env.get("RUNPOD_CPU_TYPE_ID", "").strip()
    selector_valid = bool(gpu) != bool(cpu)
    compute_error = None if selector_valid else "Exactly one of RUNPOD_GPU_TYPE or RUNPOD_CPU_TYPE_ID is required"
    checks: dict[str, str | None] = {
        "Local uv": None if shutil.which("uv") else "uv not found on PATH",
        "Project": None if (project_dir / "pyproject.toml").is_file() else "Missing pyproject.toml",
        "API key": None if key else "Set RUNPOD_API_KEY",
        "Image": None if is_digest_pinned(env.get("RUNPOD_IMAGE", "")) else "Set digest-pinned RUNPOD_IMAGE",
        "Template ID": None if template else "Set RUNPOD_TEMPLATE_ID",
        "Compute type": compute_error,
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
    if selector_valid:
        label, error = _compute_catalog_check(client, key, gpu, cpu)
        checks[label] = error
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

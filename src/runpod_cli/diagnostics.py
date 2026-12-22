"""Validate local submission configuration and read-only Runpod access."""

import shutil
from collections.abc import Mapping
from pathlib import Path

import httpx

from runpod_cli.errors import SubmissionInputError, SubmissionRuntimeError
from runpod_cli.experiments import load_experiment
from runpod_cli.images import is_digest_pinned
from runpod_cli.options import resolve_experiment_config_path
from runpod_cli.runpod.catalog import ResourceKind, RunpodCatalog
from runpod_cli.runpod.read_api import RunpodReadAPI


def check_configuration(
    project_dir: Path,
    env: Mapping[str, str],
    client: httpx.Client,
    *,
    experiment: str | None = None,
    experiment_config_path: Path | None = None,
) -> dict[str, str | None]:
    """Collect diagnostics without provisioning resources or revealing credentials.

    Returns:
        Each check mapped to an error message, or None on success.
    """
    key = env.get("RUNPOD_API_KEY", "").strip()
    gpu = env.get("RUNPOD_GPU_TYPE", "").strip()
    image = env.get("RUNPOD_IMAGE", "")
    experiment_error: str | None = None
    resolved = None
    if experiment is not None:
        try:
            resolved = load_experiment(
                project_dir,
                experiment,
                env,
                experiment_config_path=resolve_experiment_config_path(project_dir, experiment_config_path, env),
            )
            gpu = resolved.gpu_type_id
            image = resolved.image_ref
        except SubmissionInputError as error:
            experiment_error = str(error)
    output_bucket = env.get("R2_OUTPUT_BUCKET", "").strip() or env.get("R2_BUCKET", "").strip()
    storage_configured = all(
        env.get(key, "").strip() for key in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")
    ) and bool(output_bucket)
    dataset_storage_configured = bool(
        (resolved.dataset.bucket if resolved is not None and resolved.dataset is not None else None)
        or env.get("R2_DATASET_BUCKET", "").strip()
        or env.get("R2_BUCKET", "").strip()
    )
    checks: dict[str, str | None] = {
        "Local uv": None if shutil.which("uv") else "uv not found on PATH",
        "Project": None if (project_dir / "pyproject.toml").is_file() else "Missing pyproject.toml",
        "API key": None if key else "Set RUNPOD_API_KEY",
        "Image": None
        if is_digest_pinned(image)
        else "Set digest-pinned image in the experiment config file or RUNPOD_IMAGE",
        "GPU type": None if gpu else "Set RUNPOD_GPU_TYPE",
        "R2 storage": None
        if storage_configured
        else "Set R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY and R2_BUCKET",
    }
    if experiment is not None:
        checks["Experiment"] = experiment_error
        if resolved is not None and resolved.dataset is not None and not dataset_storage_configured:
            checks["Dataset storage"] = "Set R2_DATASET_BUCKET or R2_BUCKET for the selected dataset."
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

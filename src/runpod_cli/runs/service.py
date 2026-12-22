"""Runpod v2 Pod creation and detached run submission service.

Shared source, image, GPU, and disk inputs come from SubmissionOptions.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from runpod_cli.errors import SubmissionError
from runpod_cli.runpod.config import validate_compute, validate_container_disk
from runpod_cli.runpod.pods import create_run_pod
from runpod_cli.runs.pod_launcher import build_pod_command
from runpod_cli.storage.archive import MAX_SINGLE_UPLOAD_BYTES, package_run_inputs
from runpod_cli.submission import validate_project_artifacts

if TYPE_CHECKING:
    import httpx

    from runpod_cli.datasets.base import DatasetProvider
    from runpod_cli.options import SubmissionOptions
    from runpod_cli.storage.provider import StorageProvider


UPLOAD_GRACE_SECONDS = 1800
MAX_PRESIGN_SECONDS = 604800


def submit_run(  # ruff: ignore[too-many-parameters] - dataset is an optional submission input.
    storage: StorageProvider,
    api_client: httpx.Client,
    options: SubmissionOptions,
    *,
    api_key: str,
    max_runtime_seconds: int,
    dataset: DatasetProvider | None = None,
) -> tuple[str, str]:
    """Upload a run bundle and create its bounded Pod.

    Returns:
        The new UUID run ID and the bound Runpod Pod ID.

    Raises:
        SubmissionError: Runtime exceeds the presigned URL limit.
    """
    validate_compute(options.image_ref, options.gpu_type_id)
    validate_project_artifacts(options.source_archive_path, options.bootstrap_script_path)
    validate_container_disk(options.container_disk_gb)
    if max_runtime_seconds <= 0 or max_runtime_seconds + UPLOAD_GRACE_SECONDS > MAX_PRESIGN_SECONDS:
        message = "--max-runtime-minutes must be positive and no longer than 6 days 23 hours."
        raise SubmissionError(message)
    run_id = str(uuid.uuid4())
    prefix = storage.run_prefix(run_id)
    input_key = f"{prefix}input.tar.gz"
    result_key = f"{prefix}result.tar.gz"
    lifetime = max_runtime_seconds + UPLOAD_GRACE_SECONDS
    record = {
        "run_id": run_id,
        "pod_id": None,
        "pod_name": f"runpod-cli-{run_id}",
        "created_at": datetime.now(UTC).isoformat(),
        "max_runtime_seconds": max_runtime_seconds,
        "image": options.image_ref,
        "gpu_type": options.gpu_type_id,
    }
    dataset_plan = (
        dataset.prepare_for_run(run_id=run_id, expires_seconds=lifetime, run_storage=storage)
        if dataset is not None
        else None
    )
    input_bundle = package_run_inputs(
        source_archive=options.source_archive_path,
        bootstrap_script=options.bootstrap_script_path,
        experiment_config_path=options.experiment_config_path,
        dataset_staging=dataset_plan is not None and dataset_plan.manifest_url is not None,
    )
    if len(input_bundle) > MAX_SINGLE_UPLOAD_BYTES:
        message = "Input bundle exceeds R2's 4.995 GiB single-upload limit."
        raise SubmissionError(message)
    storage.put(f"{prefix}request.json", json.dumps(record, sort_keys=True).encode(), content_type="application/json")
    storage.put(input_key, input_bundle, content_type="application/gzip")
    input_url = storage.presign(input_key, operation="get_object", expires_seconds=lifetime)
    result_url = storage.presign(result_key, operation="put_object", expires_seconds=lifetime)
    config = {
        "run_id": run_id,
        "input_url": input_url,
        "result_url": result_url,
        "max_runtime_seconds": max_runtime_seconds,
    }
    if options.experiment_config_path is not None:
        config["has_experiment_config"] = True
        config["experiment_name"] = options.experiment
        config["experiment_config_sha256"] = hashlib.sha256(options.experiment_config_path.read_bytes()).hexdigest()
    if dataset_plan is not None:
        config["dataset_path"] = dataset_plan.pod_path
        if dataset_plan.manifest_url is not None:
            config["dataset_manifest_url"] = dataset_plan.manifest_url
    pod_name = f"runpod-cli-{run_id}"
    now = datetime.now(UTC)
    pod_id = create_run_pod(
        api_client,
        api_key=api_key,
        name=pod_name,
        image=options.image_ref,
        gpu_type=options.gpu_type_id,
        disk_gb=options.container_disk_gb,
        args=build_pod_command(config),
        stop_at=now + timedelta(seconds=lifetime),
    )
    record["pod_id"] = pod_id
    record["created_at"] = now.isoformat()
    storage.put(f"{prefix}request.json", json.dumps(record, sort_keys=True).encode(), content_type="application/json")
    return run_id, pod_id

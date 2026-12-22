"""Prepare Pod inputs and download detached results to the local machine."""

from __future__ import annotations

import io
import json
import tarfile
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from runpod_cli.storage.provider import StorageProvider


MAX_SINGLE_UPLOAD_BYTES = 5 * 1024**3 - 5 * 1024**2


def package_run_inputs(
    source_archive: Path,
    bootstrap_script: Path,
    experiment_config_path: Path | None = None,
    *,
    dataset_staging: bool = False,
) -> bytes:
    """Package the project, bootstrap, and the runner's small Python package.

    Returns:
        A compressed input bundle for the Pod.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.add(source_archive, arcname="project.tar.gz")
        archive.add(bootstrap_script, arcname="bootstrap.sh")
        if experiment_config_path is not None:
            archive.add(experiment_config_path, arcname="experiment.yaml")
        package_root = Path(__file__).parents[1]
        archive.add(package_root / "__init__.py", arcname="runpod_cli/__init__.py")
        archive.add(package_root / "runs/__init__.py", arcname="runpod_cli/runs/__init__.py")
        archive.add(package_root / "storage/__init__.py", arcname="runpod_cli/storage/__init__.py")
        archive.add(package_root / "runs/pod_runner.py", arcname="runpod_cli/runs/pod_runner.py")
        archive.add(package_root / "storage/archive.py", arcname="runpod_cli/storage/archive.py")
        if dataset_staging:
            archive.add(package_root / "datasets/__init__.py", arcname="runpod_cli/datasets/__init__.py")
            archive.add(package_root / "datasets/staging.py", arcname="runpod_cli/datasets/staging.py")
    return buffer.getvalue()


def download_run_result_from_storage(
    storage: StorageProvider,
    run_id: str,
    output_parent: Path,
    *,
    delete_after_download: bool,
) -> Path:
    """Download one stored result, safely extract it, then publish the local directory.

    The temporary directory keeps both the archive and partial extraction out of the
    final result path. The directory rename happens only after successful extraction.

    Returns:
        The final local result directory.

    Raises:
        ValueError: The destination already exists or the result is invalid.
    """
    run_prefix = storage.run_prefix(run_id)
    target = output_parent.resolve() / run_id
    if target.exists():
        msg = f"Destination already exists: {target}"
        raise ValueError(msg)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{run_id}-", dir=target.parent) as temp:
        staging_root = Path(temp)
        archive_path = staging_root / "result.tar.gz"
        extracted = staging_root / "result"
        storage.download_to(f"{run_prefix}result.tar.gz", archive_path)
        extract_result_archive(archive_path, extracted, run_id)
        extracted.replace(target)
    if delete_after_download:
        storage.delete_run(run_id)
    return target


def write_result_archive(root: Path, output: Path, manifest: dict[str, object]) -> Path:
    """Write logs, workload outputs, and run metadata into one result archive.

    Returns:
        The archive path.

    Raises:
        ValueError: Workload outputs contain a symlink.
    """
    if output.is_symlink() or any(path.is_symlink() for path in output.rglob("*")):
        msg = "workload outputs cannot contain symlinks"
        raise ValueError(msg)
    result = root / "result.tar.gz"
    with tarfile.open(result, "w:gz") as archive:
        archive.add(root / "stdout.log", arcname="stdout.log")
        archive.add(root / "stderr.log", arcname="stderr.log")
        archive.add(output, arcname="outputs")
        data = json.dumps(manifest, sort_keys=True).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return result


def extract_archive_safely(archive_path: Path, destination: Path) -> None:
    """Extract a tar archive while rejecting unsafe paths, links, and special files.

    Raises:
        ValueError: The archive contains an unsafe path, link, or file type.
    """
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        for member in members:
            path = Path(member.name)
            if path.is_absolute() or ".." in path.parts or member.issym() or member.islnk():
                msg = "result archive contains an unsafe path or link"
                raise ValueError(msg)
            if not (member.isdir() or member.isfile()):
                msg = "result archive contains an unsupported file type"
                raise ValueError(msg)
        archive.extractall(destination)  # ruff: ignore[tarfile-unsafe-members] - paths and member types were validated above.


def extract_result_archive(archive_path: Path, destination: Path, run_id: str) -> None:
    """Safely extract a result archive and confirm it belongs to the requested run.

    Raises:
        ValueError: The archive is malformed or belongs to another run.
    """
    extract_archive_safely(archive_path, destination)
    try:
        manifest: object = json.loads((destination / "manifest.json").read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        msg = "result archive has no valid manifest"
        raise ValueError(msg) from error
    if not isinstance(manifest, dict) or manifest.get("run_id") != run_id:
        msg = "result archive belongs to a different run"
        raise ValueError(msg)

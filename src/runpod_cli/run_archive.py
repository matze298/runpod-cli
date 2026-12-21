"""Prepare Pod inputs and download detached results to the local machine."""

from __future__ import annotations

import io
import tarfile
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from runpod_cli.run_artifacts import extract_result_archive

if TYPE_CHECKING:
    from runpod_cli.storage import RunStorage


def package_detached_run_inputs(source_archive: Path, bootstrap_script: Path) -> bytes:
    """Package the project, bootstrap, and standalone Pod support modules.

    Returns:
        A compressed input bundle for the Pod.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.add(source_archive, arcname="project.tar.gz")
        archive.add(bootstrap_script, arcname="bootstrap.sh")
        package_dir = Path(__file__).parent
        archive.add(package_dir / "pod_runner.py", arcname="pod_runner.py")
        archive.add(package_dir / "run_artifacts.py", arcname="run_artifacts.py")
    return buffer.getvalue()


def download_run_result_from_storage(
    storage: RunStorage,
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
    target = output_parent.resolve() / run_id
    if target.exists():
        msg = f"Destination already exists: {target}"
        raise ValueError(msg)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{run_id}-", dir=target.parent) as temp:
        staging_root = Path(temp)
        archive_path = staging_root / "result.tar.gz"
        extracted = staging_root / "result"
        storage.download_to(f"{storage.run_prefix(run_id)}result.tar.gz", archive_path)
        extract_result_archive(archive_path, extracted, run_id)
        extracted.replace(target)
    if delete_after_download:
        storage.delete_run(run_id)
    return target

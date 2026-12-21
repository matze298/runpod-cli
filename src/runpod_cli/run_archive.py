"""Package detached run inputs and safely publish result archives."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import tempfile
from pathlib import Path
from typing import IO, TYPE_CHECKING

from runpod_cli.errors import SubmissionError

if TYPE_CHECKING:
    from runpod_cli.storage import RunStorage


def package_inputs(source_archive: Path, bootstrap_script: Path) -> bytes:
    """Build the exact files the Pod needs from local project preparation.

    Returns:
    A gzip archive containing project source, bootstrap, and standalone Pod runner.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.add(source_archive, arcname="project.tar.gz")
        archive.add(bootstrap_script, arcname="bootstrap.sh")
        archive.add(Path(__file__).with_name("pod_runner.py"), arcname="pod_runner.py")
    return buffer.getvalue()


def download_run(storage: RunStorage, run_id: str, output_dir: Path, *, delete: bool) -> Path:
    """Stream, verify and publish one run, then optionally delete its cloud objects.

    Returns:
        The local run directory.
    """
    target = output_dir.resolve() / run_id
    with tempfile.TemporaryDirectory(prefix="runpod-download-") as temp_dir:
        archive_path = Path(temp_dir) / "result.tar.gz"
        storage.download_to(f"{storage.run_prefix(run_id)}result.tar.gz", archive_path)
        extract_verified_result(archive_path, run_id, target)
        if delete:
            storage.delete_run(run_id)
    return target


def extract_verified_result(archive_data: bytes | Path, run_id: str, target: Path) -> None:
    """Validate the result manifest, file paths and digests before publishing locally.

    Raises:
        SubmissionError: Archive paths, run ID, manifest or checksums are invalid.
    """
    if target.exists():
        message = f"Destination already exists: {target}"
        raise SubmissionError(message)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{run_id}-", dir=target.parent) as temp:
        staging = Path(temp) / "run"
        staging.mkdir()
        _extract_and_verify(archive_data, run_id, staging)
        staging.replace(target)


def _extract_and_verify(archive_data: bytes | Path, run_id: str, staging: Path) -> None:
    """Stream safe archive files to staging and validate the run manifest.

    Raises:
        SubmissionError: Archive structure, manifest, or file digests are invalid.
    """
    try:
        file_records, manifest_data = _scan_result_archive(archive_data, staging)
    except (tarfile.TarError, OSError) as error:
        message = "Result archive is corrupt."
        raise SubmissionError(message) from error
    manifest_data = _verify_result_manifest(file_records, manifest_data, run_id)
    (staging / "manifest.json").write_bytes(manifest_data)


def _scan_result_archive(
    archive_data: bytes | Path, staging: Path
) -> tuple[dict[str, dict[str, object]], bytes | None]:
    """Open a local archive and stream its members to the staging directory.

    Returns:
        File digests and the manifest bytes, if present.
    """
    if isinstance(archive_data, bytes):
        with tarfile.open(fileobj=io.BytesIO(archive_data), mode="r:gz") as archive:
            return _scan_archive_members(archive, staging)
    with tarfile.open(name=str(archive_data), mode="r:gz") as archive:
        return _scan_archive_members(archive, staging)


def _scan_archive_members(archive: tarfile.TarFile, staging: Path) -> tuple[dict[str, dict[str, object]], bytes | None]:
    """Stream safe archive members to staging and return their manifest data.

    Returns:
        File digests and the manifest bytes, if present.

    Raises:
        SubmissionError: A member path, type, or name is unsafe.
    """
    file_records: dict[str, dict[str, object]] = {}
    manifest_data: bytes | None = None
    for member in archive:
        path = Path(member.name)
        if path.is_absolute() or ".." in path.parts or member.issym() or member.islnk():
            message = "Result archive contains an unsafe path or link."
            raise SubmissionError(message)
        if member.isdir():
            continue
        if not member.isfile():
            message = "Result archive contains an unsupported file type."
            raise SubmissionError(message)
        source = archive.extractfile(member)
        if source is None:
            message = "Result archive contains an unreadable file."
            raise SubmissionError(message)
        with source:
            if member.name == "manifest.json":
                if manifest_data is not None:
                    message = "Result archive contains duplicate manifests."
                    raise SubmissionError(message)
                manifest_data = source.read(1024 * 1024 + 1)
                continue
            if member.name in file_records:
                message = "Result archive contains a duplicate file."
                raise SubmissionError(message)
            file_records[member.name] = _write_archive_file(member.name, source, staging)
    return file_records, manifest_data


def _verify_result_manifest(
    file_records: dict[str, dict[str, object]], manifest_data: bytes | None, run_id: str
) -> bytes:
    """Check the run ID and file digests from the archive manifest.

    Returns:
        The valid manifest bytes.

    Raises:
        SubmissionError: The manifest is absent, invalid, or mismatched.
    """
    if manifest_data is None or len(manifest_data) > 1024 * 1024:
        message = "Result archive has no valid manifest."
        raise SubmissionError(message)
    try:
        manifest: object = json.loads(manifest_data)
    except json.JSONDecodeError as error:
        message = "Result archive has no valid manifest."
        raise SubmissionError(message) from error
    if not isinstance(manifest, dict) or manifest.get("run_id") != run_id or manifest.get("files") != file_records:
        message = "Result manifest does not match the requested run or file checksums."
        raise SubmissionError(message)
    return manifest_data


def _write_archive_file(name: str, source: IO[bytes], staging: Path) -> dict[str, object]:
    """Write and hash one validated regular tar member.

    Returns:
        The file size and SHA-256 digest.

    """
    destination = staging / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    checksum = hashlib.sha256()
    size = 0
    with destination.open("wb") as output:
        while chunk := source.read(1024 * 1024):
            output.write(chunk)
            checksum.update(chunk)
            size += len(chunk)
    return {"size": size, "sha256": checksum.hexdigest()}

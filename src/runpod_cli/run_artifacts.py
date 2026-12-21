"""Standard-library archive format shared by the Pod runner and local CLI."""

from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path


def write_result_archive(root: Path, output: Path, manifest: dict[str, object]) -> Path:
    """Write logs, workload outputs, and run metadata into one result archive.

    Returns:
        The archive path.

    Raises:
        ValueError: Workload outputs contain a symlink.
    """
    if any(path.is_symlink() for path in output.rglob("*")):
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

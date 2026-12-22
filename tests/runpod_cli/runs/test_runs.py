"""Tests for detached submission and result archives."""

import base64
import io
import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - package import smoke test runs the fixed local interpreter command.
import sys
import tarfile
from pathlib import Path
from typing import TYPE_CHECKING, cast

import httpx
import pytest

from runpod_cli.datasets.r2 import R2Dataset
from runpod_cli.experiments import DatasetSettings
from runpod_cli.options import SubmissionOptions
from runpod_cli.runs.pod_launcher import POD_BOOTSTRAP
from runpod_cli.runs.pod_runner import run_bootstrap
from runpod_cli.runs.service import submit_run
from runpod_cli.storage.archive import (
    extract_result_archive,
    package_run_inputs,
    write_result_archive,
)

if TYPE_CHECKING:
    from runpod_cli.storage.provider import StorageProvider


class _SubmissionStorage:
    """Capture run and dataset objects for submission behavior tests."""

    def __init__(self) -> None:
        """Create an in-memory object store."""
        self.writes: dict[str, bytes] = {}
        self.bucket = "private"

    @staticmethod
    def run_prefix(_run_id: str) -> str:
        """Return the run-scoped object prefix."""
        return "runs/run-1/"

    @staticmethod
    def exists(_key: str) -> bool:
        """Report that the selected dataset object exists.

        Returns:
            True for the fixed test object.
        """
        return True

    @staticmethod
    def list_keys(_prefix: str) -> list[str]:
        """Return the selected dataset objects."""
        return ["datasets/v1/data.bin"]

    @staticmethod
    def presign(key: str, *, operation: str, expires_seconds: int) -> str:
        """Create a deterministic URL for an object operation.

        Returns:
            A URL containing the operation and key.
        """
        del expires_seconds
        return f"https://example.invalid/{operation}/{key}"

    def put(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> None:
        """Capture one object write."""
        del content_type
        self.writes[key] = data


def _archive(run_id: str, *, name: str = "outputs/model.bin") -> bytes:
    """Build a small result archive for local extraction tests.

    Returns:
        Compressed tar archive bytes.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        output = tarfile.TarInfo(name)
        output.size = 3
        archive.addfile(output, io.BytesIO(b"run"))
        manifest = json.dumps({"run_id": run_id, "exit_code": 0}).encode()
        metadata = tarfile.TarInfo("manifest.json")
        metadata.size = len(manifest)
        archive.addfile(metadata, io.BytesIO(manifest))
    return buffer.getvalue()


def test_input_bundle_contains_standalone_pod_modules(tmp_path: Path) -> None:
    """Ship the runner and shared archive code as files in the input bundle."""
    # GIVEN a local source archive and bootstrap script
    source = tmp_path / "project.tar.gz"
    bootstrap = tmp_path / "bootstrap.sh"
    source.touch()
    bootstrap.write_text("exit 0\n")

    # WHEN inputs are packaged for the Pod
    bundle = package_run_inputs(source, bootstrap)

    # THEN the packaged CLI modules are valid and import as a package
    package_root = tmp_path / "pod-root"
    package_root.mkdir()
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:gz") as archive:
        names = archive.getnames()
        assert "runpod_cli/datasets/staging.py" not in names
        for name in ("runpod_cli/runs/pod_runner.py", "runpod_cli/storage/archive.py"):
            source_file = archive.extractfile(name)
            assert source_file is not None
            module_path = package_root / name
            module_path.parent.mkdir(parents=True, exist_ok=True)
            code = source_file.read()
            module_path.write_bytes(code)
            compile(code, name, "exec")
        optional_bundle = package_run_inputs(source, bootstrap, dataset_staging=True)
        with tarfile.open(fileobj=io.BytesIO(optional_bundle), mode="r:gz") as dataset_archive:
            assert "runpod_cli/datasets/staging.py" in dataset_archive.getnames()
        (package_root / "runpod_cli/__init__.py").touch()
        (package_root / "runpod_cli/runs/__init__.py").touch()
        (package_root / "runpod_cli/storage/__init__.py").touch()
    compile(POD_BOOTSTRAP, "pod_bootstrap.py", "exec")
    subprocess.run([sys.executable, "-c", "import runpod_cli.runs.pod_runner"], cwd=package_root, check=True)


def test_submission_adds_optional_dataset_manifest_to_pod_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Attach R2 transfers only when the caller selects a dataset."""
    # GIVEN an experiment selecting one private R2 object
    source = tmp_path / "project.tar.gz"
    bootstrap = tmp_path / "runpod_bootstrap.sh"
    source.touch()
    bootstrap.touch()
    config = tmp_path / "experiment.yaml"
    config.write_text("steps: 2\n", encoding="utf-8")
    options = SubmissionOptions(tmp_path, source, bootstrap, "image@sha256:" + "a" * 64, "gpu", 50, "trial", config)

    storage = _SubmissionStorage()
    created: list[dict[str, object]] = []

    def create(_client: object, **kwargs: object) -> str:
        created.append(kwargs)
        return "pod-1"

    monkeypatch.setattr("runpod_cli.runs.service.create_run_pod", create)

    # WHEN the run is submitted
    with httpx.Client() as client:
        _run_id, pod_id = submit_run(
            cast("StorageProvider", storage),
            client,
            options,
            api_key="key",
            max_runtime_seconds=600,
            dataset=R2Dataset.from_settings(
                DatasetSettings(prefix="datasets", selector="v1/data.bin"), cast("StorageProvider", storage)
            ),
        )

    # THEN dataset metadata stays out of ordinary run records and reaches only the Pod config
    record = json.loads(storage.writes["runs/run-1/request.json"])
    transfer = json.loads(storage.writes["runs/run-1/dataset.json"])
    assert pod_id == "pod-1"
    assert "dataset" not in record
    assert transfer == [{"url": "https://example.invalid/get_object/datasets/v1/data.bin", "path": "v1/data.bin"}]
    args = created[0]["args"]
    assert isinstance(args, str)
    pod_config = json.loads(base64.b64decode(args.split()[-1]))
    assert pod_config["dataset_manifest_url"] == "https://example.invalid/get_object/runs/run-1/dataset.json"
    assert created[0]["disk_gb"] == 50  # ruff: ignore[magic-value-comparison] - default disk size is part of the payload.


def test_result_archive_keeps_run_metadata_and_outputs(tmp_path: Path) -> None:
    """Write logs and outputs under stable paths with small run metadata."""
    # GIVEN runner logs and one output file
    root = tmp_path / "runner"
    output = tmp_path / "runpod-outputs"
    root.mkdir()
    output.mkdir()
    (root / "stdout.log").write_bytes(b"hello\n")
    (root / "stderr.log").write_bytes(b"")
    (output / "model.bin").write_bytes(b"run")

    # WHEN the shared result writer creates an archive
    result = write_result_archive(root, output, {"run_id": "run-1", "exit_code": 0})

    # THEN it contains outputs and the run manifest
    target = tmp_path / "download"
    extract_result_archive(result, target, "run-1")
    assert (target / "outputs/model.bin").read_bytes() == b"run"
    assert json.loads((target / "manifest.json").read_text())["run_id"] == "run-1"


def test_result_archive_rejects_output_directory_symlink(tmp_path: Path) -> None:
    """Reject a symlink at the output root before archiving its target."""
    # GIVEN a result root and output path that points to another directory
    root = tmp_path / "runner"
    root.mkdir()
    (root / "stdout.log").touch()
    (root / "stderr.log").touch()
    outside = tmp_path / "outside"
    outside.mkdir()
    output = tmp_path / "runpod-outputs"
    output.symlink_to(outside, target_is_directory=True)

    # WHEN result archive writing checks the output tree
    with pytest.raises(ValueError, match="symlink"):
        write_result_archive(root, output, {"run_id": "run-1"})

    # THEN the symlink target is not archived


def test_result_extraction_rejects_unsafe_paths(tmp_path: Path) -> None:
    """Reject archive paths that escape the temporary extraction directory."""
    # GIVEN a result archive containing a parent traversal
    result = tmp_path / "result.tar.gz"
    result.write_bytes(_archive("run-1", name="../escape"))

    # WHEN it is extracted
    with pytest.raises(ValueError, match="unsafe path"):
        extract_result_archive(result, tmp_path / "download", "run-1")

    # THEN no file is written outside the destination
    assert not (tmp_path / "escape").exists()


def test_pod_runner_captures_logs_and_enforces_workload_deadline(tmp_path: Path) -> None:
    """Capture bootstrap output and terminate a workload when its time expires."""
    # GIVEN a bootstrap that writes both output streams
    project = tmp_path / "project"
    project.mkdir()
    bootstrap = tmp_path / "bootstrap.sh"
    stdout_path, stderr_path = tmp_path / "stdout.log", tmp_path / "stderr.log"
    bootstrap.write_text('echo "from stdout"; echo "from stderr" >&2\n')

    # WHEN it is run within its time allowance
    exit_code, timed_out = run_bootstrap(project, bootstrap, stdout_path, stderr_path, 5)

    # THEN both log files are captured and the command succeeds
    assert exit_code == 0
    assert not timed_out
    assert stdout_path.read_text() == "from stdout\n"
    assert stderr_path.read_text() == "from stderr\n"

    # WHEN a sleeping workload exceeds its allowance
    bootstrap.write_text("sleep 10\n")
    exit_code, timed_out = run_bootstrap(project, bootstrap, stdout_path, stderr_path, 1)

    # THEN the runner terminates it
    assert timed_out
    assert exit_code != 0


def test_pod_runner_enforces_deadline_after_bootstrap_closes_output(tmp_path: Path) -> None:
    """Keep the runtime deadline active after both output pipes close."""
    # GIVEN a bootstrap that closes its inherited output pipes and then sleeps
    project = tmp_path / "project"
    project.mkdir()
    bootstrap = tmp_path / "bootstrap.sh"
    bootstrap.write_text("exec >/dev/null 2>&1; sleep 10\n")

    # WHEN the runner applies a one-second workload deadline
    exit_code, timed_out = run_bootstrap(project, bootstrap, tmp_path / "stdout.log", tmp_path / "stderr.log", 1)

    # THEN the process is stopped at the deadline despite having no open output pipes
    assert timed_out
    assert exit_code != 0

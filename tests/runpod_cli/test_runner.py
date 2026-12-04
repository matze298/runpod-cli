"""Tests for Runpod submission validation and lifecycle behavior."""

from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest

from runpod_cli.errors import SubmissionError
from runpod_cli.runner import SubmissionOptions, submit
from runpod_cli.sdk import RunpodSDKManager
from runpod_cli.ssh import RunpodSSHTransport


class FakeTransferError(RuntimeError):
    """Represent a failure in one fake transport stage."""


class FakeManager(RunpodSDKManager):
    """Record Pod manager calls for one isolated run."""

    def __init__(self, events: list[tuple[object, ...]], statuses: list[str] | None = None) -> None:
        """Configure shared event storage and Pod states."""
        self.events = events
        self.statuses = statuses or ["RUNNING"]

    def create(self, options: SubmissionOptions) -> str:
        """Record Pod creation and return a fake identifier.

        Returns:
            The fake Pod identifier.
        """
        self.events.append(("create", options))
        return "pod-123"

    def get_pod(self, pod_id: str) -> dict[str, object]:
        """Return the next fake Pod state."""
        self.events.append(("get", pod_id))
        state = self.statuses.pop(0) if self.statuses else "CREATED"
        return {"status": state}

    def terminate(self, pod_id: str) -> None:
        """Record Pod cleanup."""
        self.events.append(("terminate", pod_id))


class FakeTransport(RunpodSSHTransport):
    """Record remote file and command operations."""

    def __init__(
        self,
        events: list[tuple[object, ...]],
        command_status: int = 0,
        fail_at: str | None = None,
    ) -> None:
        """Configure event storage and optional injected failure."""
        self.events = events
        self.command_status = command_status
        self.fail_at = fail_at

    def is_ready(self, pod_id: str) -> bool:
        """Return readiness for the fake transport."""
        del pod_id
        return self.fail_at != "readiness"

    def upload(self, pod_id: str, local_path: Path, remote_path: PurePosixPath) -> None:
        """Record wheel upload and optionally fail.

        Raises:
            FakeTransferError: If upload failure is configured.
        """
        self.events.append(("upload", pod_id, local_path, remote_path))
        if self.fail_at == "upload":
            raise FakeTransferError

    def install_wheel(self, pod_id: str, remote_path: PurePosixPath) -> None:
        """Record remote wheel installation and optionally fail.

        Raises:
            FakeTransferError: If installation failure is configured.
        """
        self.events.append(("install", pod_id, remote_path))
        if self.fail_at == "install":
            raise FakeTransferError

    def prepare_output(self, pod_id: str, remote_path: PurePosixPath) -> None:
        """Record remote output directory preparation."""
        self.events.append(("prepare_output", pod_id, remote_path))

    def run(self, pod_id: str, command: tuple[str, ...]) -> int:
        """Record execution and return the configured exit code.

        Returns:
            The configured exit code.
        """
        self.events.append(("run", pod_id, command))
        return self.command_status

    def download_output(self, pod_id: str, remote_path: PurePosixPath, local_path: Path) -> None:
        """Record output retrieval and optionally fail.

        Raises:
            FakeTransferError: If output retrieval failure is configured.
        """
        self.events.append(("download", pod_id, remote_path, local_path))
        if self.fail_at == "download":
            raise FakeTransferError


def test_rejects_image_without_digest_before_creating_pod(
    submission_options: SubmissionOptions,
) -> None:
    """Require digest pinning before any cloud resource is created."""
    # GIVEN an image reference without a digest
    events: list[tuple[object, ...]] = []

    # WHEN submission is attempted
    with pytest.raises(SubmissionError, match="digest"):
        submit(
            replace(submission_options, image_ref="ghcr.io/org/repo:latest"),
            manager=FakeManager(events),
            transport=FakeTransport(events),
        )

    # THEN validation fails before creating a Pod
    assert events == []  # ruff: ignore[assert] - pytest expectation.


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("template_id", "", "template ID"),
        ("gpu_type_id", "", "GPU type"),
        ("command", (), "command"),
    ],
)
def test_rejects_missing_submission_settings_before_creating_pod(
    submission_options: SubmissionOptions, field: str, value: object, message: str
) -> None:
    """Validate required submission settings before creating a Pod."""
    # GIVEN a required submission option is empty
    events: list[tuple[object, ...]] = []
    options = replace(submission_options, **{field: value})

    # WHEN submission is attempted
    with pytest.raises(SubmissionError, match=message):
        submit(options, manager=FakeManager(events), transport=FakeTransport(events))

    # THEN validation fails before creating a Pod
    assert events == []  # ruff: ignore[assert] - pytest expectation.


@pytest.mark.parametrize(
    ("gpu_type_id", "cpu_type_id", "gpu_count", "volume_in_gb", "message"),
    [
        (None, None, 1, 0, "Exactly one"),
        ("gpu-123", "cpu-123", 1, 0, "Exactly one"),
        ("gpu-123", None, 0, 0, "GPU count"),
        ("gpu-123", None, 1, -1, "volume"),
        (None, "cpu-123", 2, 0, "GPU count"),
        (None, "cpu-123", 1, 10, "CPU Pods do not support"),
    ],
)
def test_rejects_invalid_compute_and_volume_options_before_creating_pod(  # ruff: ignore[too-many-arguments, too-many-positional-arguments] - pytest parametrization.
    submission_options: SubmissionOptions,
    gpu_type_id: str | None,
    cpu_type_id: str | None,
    gpu_count: int,
    volume_in_gb: int,
    message: str,
) -> None:
    """Reject invalid resource combinations and sizes before creating a Pod."""
    events: list[tuple[object, ...]] = []
    options = replace(
        submission_options,
        gpu_type_id=gpu_type_id,
        cpu_type_id=cpu_type_id,
        gpu_count=gpu_count,
        volume_in_gb=volume_in_gb,
    )

    with pytest.raises(SubmissionError, match=message):
        submit(options, manager=FakeManager(events), transport=FakeTransport(events))

    assert events == []  # ruff: ignore[assert] - pytest expectation.


def test_runs_wheel_and_cleans_up_after_nonzero_command(
    submission_options: SubmissionOptions,
) -> None:
    """Retrieve results and terminate the fresh Pod even on command failure."""
    # GIVEN a valid submission whose remote command exits nonzero
    events: list[tuple[object, ...]] = []

    # WHEN the submission completes
    result = submit(
        submission_options,
        manager=FakeManager(events),
        transport=FakeTransport(events, command_status=7),
    )

    # THEN outputs are retrieved and the Pod is terminated
    assert result == 7  # ruff: ignore[assert, magic-value-comparison] - pytest expectation.
    assert [event[0] for event in events] == [  # ruff: ignore[assert] - pytest expectation.
        "create",
        "get",
        "upload",
        "install",
        "prepare_output",
        "run",
        "download",
        "terminate",
    ]


def test_terminates_pod_when_startup_times_out(
    submission_options: SubmissionOptions,
) -> None:
    """Clean up a fresh Pod when it never becomes ready."""
    # GIVEN the Pod remains unready past the startup deadline
    events: list[tuple[object, ...]] = []

    # WHEN submission waits for startup
    with pytest.raises(TimeoutError, match="startup"):
        submit(
            replace(submission_options, startup_timeout_seconds=0.001),
            manager=FakeManager(events, statuses=["CREATED", "CREATED"]),
            transport=FakeTransport(events),
        )

    # THEN it raises a timeout and terminates the Pod
    assert events[0][0] == "create"  # ruff: ignore[assert] - pytest expectation.
    assert events[-1] == ("terminate", "pod-123")  # ruff: ignore[assert] - pytest expectation.
    assert all(event[0] == "get" for event in events[1:-1])  # ruff: ignore[assert] - pytest expectation.


@pytest.mark.parametrize("stage", ["upload", "install", "download"])
def test_terminates_pod_when_transfer_stage_fails(submission_options: SubmissionOptions, stage: str) -> None:
    """Clean up the Pod after transfer, installation, or output retrieval errors."""
    # GIVEN one transfer stage is configured to fail
    events: list[tuple[object, ...]] = []

    # WHEN submission reaches that stage
    with pytest.raises(FakeTransferError):
        submit(
            submission_options,
            manager=FakeManager(events),
            transport=FakeTransport(events, fail_at=stage),
        )

    # THEN the error propagates and the Pod is terminated
    assert events[-1] == ("terminate", "pod-123")  # ruff: ignore[assert] - pytest expectation.


def test_waits_for_ssh_readiness(submission_options: SubmissionOptions) -> None:
    """Terminate only after SSH readiness times out."""
    # GIVEN a running Pod whose SSH endpoint is not ready
    events: list[tuple[object, ...]] = []
    manager = FakeManager(events, statuses=["RUNNING"] * 100)
    # WHEN startup times out
    with pytest.raises(TimeoutError, match="startup"):
        submit(
            replace(submission_options, startup_timeout_seconds=0.001),
            manager=manager,
            transport=FakeTransport(events, fail_at="readiness"),
        )
    # THEN no upload occurs and the Pod is terminated
    assert not any(event[0] == "upload" for event in events)  # ruff: ignore[assert] - pytest expectation.
    assert events[-1] == ("terminate", "pod-123")  # ruff: ignore[assert] - pytest expectation.

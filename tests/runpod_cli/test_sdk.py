"""Tests for the Runpod SDK adapter."""

from dataclasses import replace
from typing import cast

import pytest

from runpod_cli.errors import SubmissionError
from runpod_cli.runner import SubmissionOptions
from runpod_cli.sdk import RunpodSDKManager, runpod


def test_sdk_manager_uses_template_sdk_and_account_ssh_key(
    submission_options: SubmissionOptions, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Create and delete a Pod through SDK methods without external resources."""
    # GIVEN SDK operations and account SSH key retrieval are faked
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(runpod, "api_key", None)

    def get_user(*, api_key: str) -> dict[str, str]:
        assert api_key == "unit-test-key"  # ruff: ignore[assert] - pytest expectation.
        return {"pubKey": "ssh-ed25519 test-key"}

    monkeypatch.setattr(runpod, "get_user", get_user)

    def create_pod(**kwargs: object) -> dict[str, str]:
        calls.append(("create", kwargs))
        return {"id": "pod-456"}

    monkeypatch.setattr(runpod, "create_pod", create_pod)
    monkeypatch.setattr(runpod, "get_pod", lambda pod_id: {"id": pod_id, "status": "RUNNING"})
    monkeypatch.setattr(runpod, "terminate_pod", lambda pod_id: calls.append(("terminate", pod_id)))

    # WHEN a Pod is created, inspected, and terminated
    manager = RunpodSDKManager("unit-test-key")
    options = replace(submission_options, gpu_count=2, volume_in_gb=25)
    pod_id = manager.create(options)
    pod = manager.get_pod(pod_id)
    manager.terminate(pod_id)

    # THEN the configured template, image, port, and key are used
    assert pod_id == "pod-456"  # ruff: ignore[assert] - pytest expectation.
    assert pod == {"id": "pod-456", "status": "RUNNING"}  # ruff: ignore[assert] - pytest expectation.
    create_kwargs = cast("dict[str, object]", calls[0][1])
    assert create_kwargs["template_id"] == "template-123"  # ruff: ignore[assert] - pytest expectation.
    assert create_kwargs["image_name"] == submission_options.image_ref  # ruff: ignore[assert] - pytest expectation.
    assert create_kwargs["gpu_type_id"] == options.gpu_type_id  # ruff: ignore[assert] - pytest expectation.
    assert create_kwargs["gpu_count"] == 2  # ruff: ignore[assert, magic-value-comparison] - pytest expectation.
    assert "instance_id" not in create_kwargs  # ruff: ignore[assert] - GPU Pod does not use a CPU selector.
    assert create_kwargs["volume_in_gb"] == 25  # ruff: ignore[assert, magic-value-comparison] - pytest expectation.
    assert create_kwargs["container_disk_in_gb"] == options.container_disk_gb  # ruff: ignore[assert] - pytest expectation.
    assert create_kwargs["ports"] == "22/tcp"  # ruff: ignore[assert] - pytest expectation.
    assert create_kwargs["env"] == {"PUBLIC_KEY": "ssh-ed25519 test-key"}  # ruff: ignore[assert] - pytest expectation.
    assert calls[-1] == ("terminate", "pod-456")  # ruff: ignore[assert] - pytest expectation.


def test_sdk_manager_creates_cpu_pod_without_local_volume(
    submission_options: SubmissionOptions, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use Runpod's CPU selector and default volume mount for CPU Pods."""
    calls: list[dict[str, object]] = []

    def get_user(*, api_key: str) -> dict[str, str]:
        del api_key
        return {"pubKey": "ssh-ed25519 test-key"}

    monkeypatch.setattr(runpod, "get_user", get_user)
    monkeypatch.setattr(runpod, "create_pod", lambda **kwargs: calls.append(kwargs) or {"id": "cpu-pod"})
    options = replace(
        submission_options,
        gpu_type_id=None,
        cpu_type_id="cpu3g-4-16",
        volume_in_gb=0,
    )

    pod_id = RunpodSDKManager("unit-test-key").create(options)

    assert pod_id == "cpu-pod"  # ruff: ignore[assert] - pytest expectation.
    assert calls[0]["instance_id"] == "cpu3g-4-16"  # ruff: ignore[assert] - pytest expectation.
    assert "gpu_type_id" not in calls[0]  # ruff: ignore[assert] - CPU Pod does not use a GPU selector.
    assert "gpu_count" not in calls[0]  # ruff: ignore[assert] - CPU Pod does not request GPUs.
    assert calls[0]["volume_in_gb"] == 0  # ruff: ignore[assert] - CPU has no local volume.
    assert calls[0]["container_disk_in_gb"] == submission_options.container_disk_gb  # ruff: ignore[assert] - disk remains independent.
    assert "volume_mount_path" not in calls[0]  # ruff: ignore[assert] - no custom mount path is passed.


def test_sdk_manager_requires_api_key() -> None:
    """Reject absent API credentials before using the SDK."""
    # GIVEN no API key
    # WHEN the SDK manager is initialized
    with pytest.raises(SubmissionError) as error:
        RunpodSDKManager("")

    # THEN a validation error names the missing key
    assert "RUNPOD_API_KEY" in str(error.value)  # ruff: ignore[assert] - pytest expectation.

"""Tests for the Runpod SDK adapter."""

from dataclasses import replace
from typing import cast

import pytest

from runpod_cli.errors import SubmissionError
from runpod_cli.runner import SubmissionOptions
from runpod_cli.sdk import RunpodSDKManager, runpod


@pytest.mark.parametrize("template_id", ["template-123", None])
def test_sdk_manager_uses_runpod_ssh_key_injection(
    submission_options: SubmissionOptions, monkeypatch: pytest.MonkeyPatch, template_id: str | None
) -> None:
    """Create and delete a Pod through SDK methods without external resources."""
    # GIVEN SDK operations are faked and unexpected GraphQL key lookup is blocked
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(runpod, "api_key", None)

    def unexpected_user_lookup(*, api_key: str) -> dict[str, str]:
        assert api_key == "unit-test-key"  # ruff: ignore[assert] - fail only if lookup is attempted.
        message = "Pod creation should rely on Runpod's start_ssh key injection"
        raise AssertionError(message)

    monkeypatch.setattr(runpod, "get_user", unexpected_user_lookup)

    def create_pod(**kwargs: object) -> dict[str, str]:
        calls.append(("create", kwargs))
        return {"id": "pod-456"}

    monkeypatch.setattr(runpod, "create_pod", create_pod)
    monkeypatch.setattr(runpod, "get_pod", lambda pod_id: {"id": pod_id, "status": "RUNNING"})
    monkeypatch.setattr(runpod, "terminate_pod", lambda pod_id: calls.append(("terminate", pod_id)))

    # WHEN a Pod is created, inspected, and terminated
    manager = RunpodSDKManager("unit-test-key")
    pod_id = manager.create(replace(submission_options, template_id=template_id))
    pod = manager.get_pod(pod_id)
    manager.terminate(pod_id)

    # THEN the optional template, image, and Runpod SSH injection are used
    assert pod_id == "pod-456"  # ruff: ignore[assert] - pytest expectation.
    assert pod == {"id": "pod-456", "status": "RUNNING"}  # ruff: ignore[assert] - pytest expectation.
    create_kwargs = cast("dict[str, object]", calls[0][1])
    assert create_kwargs["template_id"] == template_id  # ruff: ignore[assert] - pytest expectation.
    assert create_kwargs["image_name"] == submission_options.image_ref  # ruff: ignore[assert] - pytest expectation.
    assert create_kwargs["ports"] == "22/tcp"  # ruff: ignore[assert] - pytest expectation.
    assert create_kwargs["start_ssh"] is True  # ruff: ignore[assert] - pytest expectation.
    assert "env" not in create_kwargs  # ruff: ignore[assert] - do not forward SSH keys as env.
    assert calls[-1] == ("terminate", "pod-456")  # ruff: ignore[assert] - pytest expectation.


def test_sdk_manager_requires_api_key() -> None:
    """Reject absent API credentials before using the SDK."""
    # GIVEN no API key
    # WHEN the SDK manager is initialized
    with pytest.raises(SubmissionError) as error:
        RunpodSDKManager("")

    # THEN a validation error names the missing key
    assert "RUNPOD_API_KEY" in str(error.value)  # ruff: ignore[assert] - pytest expectation.

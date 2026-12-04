"""Tests for SSH transfer and output handling."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path, PurePosixPath
from typing import Self

import pytest

from runpod_cli.ssh import RunpodSSHTransport


class FakeConnection:
    """Provide a local archive in place of remote SFTP."""

    def __enter__(self) -> Self:
        """Return the active fake connection."""
        return self

    def __exit__(self, *_args: object) -> None:
        """Close the fake context without external resources."""
        return

    @staticmethod
    def get_file(_remote_path: str, local_path: str) -> None:
        """Write one expected Runpod output archive."""
        content = b"remote result"
        with tarfile.open(local_path, "w:gz") as archive:
            member = tarfile.TarInfo("runpod-outputs/results.csv")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))


def test_output_collision_preserves_existing_local_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject output name collisions before moving or overwriting local files."""
    # GIVEN local output already contains a file with the same name as the remote result
    local_output = tmp_path / "outputs"
    local_output.mkdir()
    existing = local_output / "results.csv"
    existing.write_text("keep this local result")
    transport = RunpodSSHTransport()
    monkeypatch.setattr(transport, "prepare_output", lambda *_args: None)
    monkeypatch.setattr(transport, "run", lambda *_args: 0)
    monkeypatch.setattr(RunpodSSHTransport, "_connection", staticmethod(lambda _pod_id: FakeConnection()))

    # WHEN the remote output archive is retrieved
    with pytest.raises(FileExistsError, match=r"results\.csv"):
        transport.download_output("pod-123", PurePosixPath("/runpod-outputs"), local_output)

    # THEN the existing local file remains unchanged
    assert existing.read_text() == "keep this local result"  # ruff: ignore[assert] - pytest expectation.


def test_runpod_cli_connection_exit_is_reported_as_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat the Runpod CLI helper's connection exit as a retryable readiness miss."""

    # GIVEN the Runpod CLI SSH helper exits when it cannot connect
    def failed_connection(_pod_id: str) -> FakeConnection:
        raise SystemExit(1)

    monkeypatch.setattr(RunpodSSHTransport, "_connection", staticmethod(failed_connection))

    # WHEN transport readiness is checked
    ready = RunpodSSHTransport().is_ready("pod-123")

    # THEN the runner can continue polling instead of exiting the process
    assert ready is False  # ruff: ignore[assert] - pytest expectation.

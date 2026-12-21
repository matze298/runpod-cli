"""Tests for shared project preparation."""

from pathlib import Path

import pytest

from runpod_cli.errors import SubmissionInputError
from runpod_cli.submission import prepare_submission


def test_prepare_submission_builds_shared_options_and_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Build the source once and expose it through SubmissionOptions."""
    # GIVEN a valid project and bootstrap script
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").touch()
    bootstrap = project / "runpod_bootstrap.sh"
    bootstrap.touch()
    archives: list[Path] = []

    def build_archive(source: Path, destination: Path) -> Path:
        assert source == project
        destination.touch()
        archives.append(destination)
        return destination

    monkeypatch.setattr("runpod_cli.submission.build_source_archive", build_archive)

    # WHEN common submission options are prepared
    with prepare_submission(project, "image@sha256:" + "a" * 64, "gpu") as options:
        # THEN all workflows can consume the same options while the archive is alive
        assert options.project_dir == project
        assert options.source_archive_path == archives[0]
        assert options.source_archive_path.is_file()
        assert options.bootstrap_script_path == bootstrap
        assert options.gpu_type_id == "gpu"

    # THEN the temporary archive is cleaned up after submission setup ends
    assert not archives[0].exists()


def test_prepare_submission_rejects_missing_bootstrap(tmp_path: Path) -> None:
    """Reject incomplete projects before running a Pod."""
    # GIVEN a project with metadata but no bootstrap
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").touch()

    # WHEN submission options are prepared
    with (
        pytest.raises(SubmissionInputError, match="bootstrap script"),
        prepare_submission(project, "image@sha256:" + "a" * 64, "gpu"),
    ):
        pytest.fail("missing bootstrap should stop preparation")

    # THEN no Pod is submitted

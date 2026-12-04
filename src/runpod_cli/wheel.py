"""Build a local project wheel independently of Runpod."""

import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed uv arguments.
from pathlib import Path

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError


def build_wheel(project_dir: Path, output_dir: Path) -> Path:
    """Build one wheel from a local uv project and return its path.

    Returns:
        The single wheel produced by uv.

    Raises:
        SubmissionError: If project metadata or the uv executable is missing.
        SubmissionRuntimeError: If the build does not produce exactly one wheel.
    """
    if not (project_dir / "pyproject.toml").is_file():
        message = f"Project directory has no pyproject.toml: {project_dir}"
        raise SubmissionError(message)
    uv = shutil.which("uv")
    if uv is None:
        message = "Install uv and ensure it is available on PATH."
        raise SubmissionError(message)
    output_dir.mkdir(parents=True, exist_ok=True)
    # The uv executable and argument vector are explicit; the shell is not used.
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed arguments, without a shell.
        [uv, "build", "--wheel", "--out-dir", str(output_dir), str(project_dir)],
        check=True,
    )
    wheels = sorted(output_dir.glob("*.whl"))
    if len(wheels) != 1:
        message = f"Expected uv build to produce one wheel, found {len(wheels)}."
        raise SubmissionRuntimeError(message)
    return wheels[0]

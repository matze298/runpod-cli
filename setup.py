# /// script
# requires-python = ">=3.11"
# dependencies = ["click>=8.1,<9"]
# ///

"""Bootstrap the locked project environment and Git hooks."""

from __future__ import annotations

import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - uv is invoked with fixed argument lists.
from pathlib import Path

import click


@click.command()
def main() -> None:
    """Set up the locked development environment and install prek hooks.

    Raises:
        click.ClickException: If uv is unavailable or a setup command fails.
    """
    uv = shutil.which("uv")
    if uv is None:
        message = "Install uv and make sure it is on PATH."
        raise click.ClickException(message)

    root = Path(__file__).resolve().parent
    if not (root / "uv.lock").exists():
        try:
            subprocess.run([uv, "lock"], cwd=root, check=True)  # ruff: ignore[subprocess-without-shell-equals-true] - fixed uv arguments.
        except subprocess.CalledProcessError as error:
            message = f"uv lock exited with {error.returncode}."
            raise click.ClickException(message) from error

    commands = (
        [uv, "sync", "--locked", "--group", "dev", "--no-active"],
        [uv, "run", "--no-sync", "--no-active", "prek", "install"],
    )
    try:
        for command in commands:
            subprocess.run(command, cwd=root, check=True)  # ruff: ignore[subprocess-without-shell-equals-true] - fixed uv arguments.
    except subprocess.CalledProcessError as error:
        command = " ".join(error.cmd[1:])
        message = f"{command} exited with {error.returncode}."
        raise click.ClickException(message) from error


if __name__ == "__main__":
    main()

# /// script
# requires-python = ">=3.11"
# dependencies = ["click>=8.1,<9"]
# ///

"""Bootstrap the locked project environment and Git hooks."""

import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - uv is invoked with fixed argument lists.
from pathlib import Path

import click


@click.command()
def main() -> None:
    """Set up the project virtual environment and install the Git pre-commit hook.

    Raises:
        click.ClickException: If uv is unavailable or a setup command fails.
    """
    uv = shutil.which("uv")
    if uv is None:
        message = "Install uv and make sure it is on PATH."
        raise click.ClickException(message)

    root = Path(__file__).resolve().parent
    try:
        subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed uv arguments, without a shell.
            [uv, "sync", "--locked", "--all-groups", "--no-active"],
            cwd=root,
            check=True,
        )
        subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed uv arguments, without a shell.
            [uv, "run", "--no-sync", "--no-active", "prek", "install"], cwd=root, check=True
        )
    except subprocess.CalledProcessError as error:
        command = " ".join(error.cmd[1:])
        message = f"{command} exited with {error.returncode}."
        raise click.ClickException(message) from error


if __name__ == "__main__":
    main()

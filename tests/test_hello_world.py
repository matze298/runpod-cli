"""Tests for the manual hello-world integration script."""

import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - controlled test subprocess.
from pathlib import Path


def test_hello_world_script_supplies_default_gpu_type(tmp_path: Path) -> None:
    """Use a default GPU when no Runpod dotenv configuration is present."""
    # GIVEN an isolated checkout and a fake uv executable
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = scripts_dir / "hello_world.sh"
    shutil.copy2(Path(__file__).parents[1] / "scripts" / "hello_world.sh", script)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$@" > "$UV_ARGS_FILE"\n'
        "output_dir=''\n"
        "previous=''\n"
        'for argument in "$@"; do\n'
        '  if [ "$previous" = \'--output-dir\' ]; then output_dir="$argument"; fi\n'
        '  previous="$argument"\n'
        "done\n"
        'mkdir -p "$output_dir"\n'
        "printf 'Hello from Runpod!\\n' > \"$output_dir/hello-world.txt\"\n",
        encoding="utf-8",
    )
    fake_uv.chmod(0o755)
    environment = os.environ.copy()
    for key in ("RUNPOD_ENV_FILE", "RUNPOD_IMAGE", "RUNPOD_GPU_TYPE"):
        environment.pop(key, None)
    args_file = tmp_path / "uv-args.txt"
    environment.update(PATH=f"{bin_dir}:{environment['PATH']}", UV_ARGS_FILE=str(args_file))

    # WHEN the hello-world script runs without explicit GPU configuration
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed arguments, no shell.
        ["/bin/bash", str(script)], capture_output=True, check=False, env=environment, text=True
    )

    # THEN it submits with the lightweight smoke-test GPU default
    assert result.returncode == 0, result.stderr  # ruff: ignore[assert] - subprocess should complete.
    assert "--gpu-type\nNVIDIA RTX A4000\n" in args_file.read_text(encoding="utf-8")  # ruff: ignore[assert]
    assert "Hello from Runpod!" in result.stdout  # ruff: ignore[assert] - marker is displayed.

"""Tests for the manual hello-world integration script."""

import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - controlled test subprocess.
from pathlib import Path


def test_hello_world_script_supplies_image_and_gpu_defaults(tmp_path: Path) -> None:
    """Supply image and GPU settings when dotenv contains only the API key."""
    # GIVEN an isolated checkout and a fake uv executable
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = scripts_dir / "hello_world.sh"
    shutil.copy2(Path(__file__).parents[1] / "scripts" / "hello_world.sh", script)
    (tmp_path / ".env.runpod").write_text("RUNPOD_API_KEY=test-key\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        "#!/bin/sh\n"
        'if [ "$4" = "python" ]; then exit 0; fi\n'
        'printf "RUNPOD_ENV_FILE=%s\\n" "$RUNPOD_ENV_FILE" > "$UV_ARGS_FILE"\n'
        'printf \'%s\\n\' "$@" >> "$UV_ARGS_FILE"\n'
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

    # WHEN the hello-world script runs without environment overrides
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed arguments, no shell.
        ["/bin/bash", str(script)], capture_output=True, check=False, env=environment, text=True
    )

    # THEN it loads the token config and supplies image/GPU defaults to the CLI
    assert result.returncode == 0, result.stderr  # ruff: ignore[assert] - subprocess should complete.
    args = args_file.read_text(encoding="utf-8")
    assert f"RUNPOD_ENV_FILE={tmp_path / '.env.runpod'}" in args  # ruff: ignore[assert] - expected config source.
    expected_image = (
        "--image\n"
        "runpod/base:2.1.1-ubuntu2404@sha256:c5838b70cc85d29ef1b30dce9482da51d20872767a5f92ff911d3df854b82f65\n"
    )
    assert expected_image in args  # ruff: ignore[assert] - fixed public image for the smoke test.
    assert "--gpu-type\nNVIDIA RTX A4000\n" in args  # ruff: ignore[assert] - lightweight smoke-test GPU.
    assert "Hello from Runpod!" in result.stdout  # ruff: ignore[assert] - marker is displayed.

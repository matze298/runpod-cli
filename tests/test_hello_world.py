"""Tests for the manual hello-world integration script."""

import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - controlled test subprocess.
from pathlib import Path


def test_hello_world_script_uses_repo_env_file_without_image_gpu_fallbacks(tmp_path: Path) -> None:
    """Use the repository's .env.runpod file for image and GPU settings."""
    # GIVEN an isolated checkout and a fake uv executable
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = scripts_dir / "hello_world.sh"
    shutil.copy2(Path(__file__).parents[1] / "scripts" / "hello_world.sh", script)
    (tmp_path / ".env.runpod").write_text(
        "RUNPOD_API_KEY=test-key\nRUNPOD_IMAGE=example@sha256:" + "a" * 64 + '\nRUNPOD_GPU_TYPE="NVIDIA RTX A4000"\n',
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        "#!/bin/sh\n"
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

    # THEN it loads the repo config and delegates image/GPU settings to the CLI
    assert result.returncode == 0, result.stderr  # ruff: ignore[assert] - subprocess should complete.
    args = args_file.read_text(encoding="utf-8")
    assert f"RUNPOD_ENV_FILE={tmp_path / '.env.runpod'}" in args  # ruff: ignore[assert] - expected config source.
    assert "--image\n" not in args  # ruff: ignore[assert] - CLI reads image from dotenv.
    assert "--gpu-type\n" not in args  # ruff: ignore[assert] - CLI reads GPU type from dotenv.
    assert "Hello from Runpod!" in result.stdout  # ruff: ignore[assert] - marker is displayed.

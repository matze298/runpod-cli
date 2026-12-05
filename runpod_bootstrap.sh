#!/bin/sh
set -eu

uv_bin=${RUNPOD_CLI_UV:-uv}
"$uv_bin" sync --locked --inexact --no-dev
exec "$uv_bin" run --locked --no-sync python -c 'from pathlib import Path; output = Path("/runpod-outputs/hello-world.txt"); output.write_text("Hello from Runpod!\n", encoding="utf-8"); print("Hello from Runpod!")'

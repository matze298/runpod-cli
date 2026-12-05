#!/bin/sh
set -eu

uv_bin=${RUNPOD_CLI_UV:-uv}
if [ -n "${UV_PYTHON:-}" ]; then
  uv_python=$UV_PYTHON
elif [ -n "${UV_PROJECT_ENVIRONMENT:-}" ] && [ -x "${UV_PROJECT_ENVIRONMENT}/bin/python" ]; then
  uv_python="${UV_PROJECT_ENVIRONMENT}/bin/python"
else
  uv_python=${RUNPOD_CLI_PYTHON:-python}
fi

"$uv_bin" sync --python "$uv_python" --locked --inexact --no-dev
exec "$uv_bin" run --python "$uv_python" --locked --no-sync python -c 'from pathlib import Path; output = Path("/runpod-outputs/hello-world.txt"); output.write_text("Hello from Runpod!\n", encoding="utf-8"); print("Hello from Runpod!")'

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
experiment_config=${RUNPOD_EXPERIMENT_CONFIG:-experiments/hello-world.yaml}
export RUNPOD_OUTPUTS=/runpod-outputs
exec "$uv_bin" run --python "$uv_python" --locked --no-sync python examples/hello_world.py "$experiment_config"

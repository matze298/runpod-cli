#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT_ROOT="${REPO_ROOT}/runpod-output"
mkdir -p "${OUTPUT_ROOT}"
OUTPUT_DIR="$(mktemp -d "${OUTPUT_ROOT}/manual-hello-world.XXXXXX")"

if [[ -z "${RUNPOD_ENV_FILE:-}" && -f "${REPO_ROOT}/.env.runpod" ]]; then
  export RUNPOD_ENV_FILE="${REPO_ROOT}/.env.runpod"
fi

uv run --project "${REPO_ROOT}" runpod-cli submit \
  --project-dir "${REPO_ROOT}" \
  --output-dir "${OUTPUT_DIR}" \
  --remote-output-dir /runpod-outputs \
  -- python -c 'from pathlib import Path; output = Path("/runpod-outputs/hello-world.txt"); output.write_text("Hello from Runpod!\n", encoding="utf-8"); print("Hello from Runpod!")'

printf '\nDownloaded marker: %s\n' "${OUTPUT_DIR}/hello-world.txt"
cat "${OUTPUT_DIR}/hello-world.txt"

#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT_ROOT="${REPO_ROOT}/runpod-output"
mkdir -p "${OUTPUT_ROOT}"
OUTPUT_DIR="$(mktemp -d "${OUTPUT_ROOT}/manual-hello-world.XXXXXX")"

if [[ -z "${RUNPOD_ENV_FILE:-}" && -f "${REPO_ROOT}/.env.runpod" ]]; then
  export RUNPOD_ENV_FILE="${REPO_ROOT}/.env.runpod"
fi

dotenv_value() {
  uv run --project "${REPO_ROOT}" python -c \
    'from dotenv import dotenv_values; import sys; print(dotenv_values(sys.argv[1]).get(sys.argv[2]) or "")' \
    "${RUNPOD_ENV_FILE}" "$1"
}

RUNPOD_IMAGE="${RUNPOD_IMAGE:-}"
RUNPOD_GPU_TYPE="${RUNPOD_GPU_TYPE:-}"
if [[ -n "${RUNPOD_ENV_FILE:-}" && -f "${RUNPOD_ENV_FILE}" ]]; then
  if [[ -z "${RUNPOD_IMAGE}" ]]; then
    RUNPOD_IMAGE="$(dotenv_value RUNPOD_IMAGE)"
  fi
  if [[ -z "${RUNPOD_GPU_TYPE}" ]]; then
    RUNPOD_GPU_TYPE="$(dotenv_value RUNPOD_GPU_TYPE)"
  fi
fi
RUNPOD_IMAGE="${RUNPOD_IMAGE:-runpod/base:2.1.1-ubuntu2404@sha256:c5838b70cc85d29ef1b30dce9482da51d20872767a5f92ff911d3df854b82f65}"
RUNPOD_GPU_TYPE="${RUNPOD_GPU_TYPE:-NVIDIA RTX A4000}"

uv run --project "${REPO_ROOT}" runpod-cli submit \
  --project-dir "${REPO_ROOT}" \
  --image "${RUNPOD_IMAGE}" \
  --gpu-type "${RUNPOD_GPU_TYPE}" \
  --output-dir "${OUTPUT_DIR}" \
  --remote-output-dir /runpod-outputs \
  -- python -c 'from pathlib import Path; output = Path("/runpod-outputs/hello-world.txt"); output.write_text("Hello from Runpod!\n", encoding="utf-8"); print("Hello from Runpod!")'

printf '\nDownloaded marker: %s\n' "${OUTPUT_DIR}/hello-world.txt"
cat "${OUTPUT_DIR}/hello-world.txt"

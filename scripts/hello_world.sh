#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT_ROOT="${REPO_ROOT}/runpod-output"
mkdir -p "${OUTPUT_ROOT}"
SUBMISSION_LOG="$(mktemp)"
trap 'rm -f "${SUBMISSION_LOG}"' EXIT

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
  --watch 2>&1 | tee "${SUBMISSION_LOG}"

RUN_ID="$(sed -nE 's/^Submitted detached run ([[:xdigit:]-]+) \(Pod .*/\1/p' "${SUBMISSION_LOG}" | tail -n 1)"
if [[ -z "${RUN_ID}" ]]; then
  printf 'Could not find the submitted run ID in CLI output.\n' >&2
  exit 1
fi

uv run --project "${REPO_ROOT}" runpod-cli runs download "${RUN_ID}" --delete --output-dir "${OUTPUT_ROOT}"

printf '\nDownloaded marker: %s\n' "${OUTPUT_ROOT}/${RUN_ID}/outputs/hello-world.txt"
cat "${OUTPUT_ROOT}/${RUN_ID}/outputs/hello-world.txt"

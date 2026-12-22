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

uv run --project "${REPO_ROOT}" runpod-cli submit \
  --project-dir "${REPO_ROOT}" \
  --experiment hello-world \
  --watch 2>&1 | tee "${SUBMISSION_LOG}"

RUN_ID="$(sed -nE 's/^Submitted detached run ([[:xdigit:]-]+) \(Pod .*/\1/p' "${SUBMISSION_LOG}" | tail -n 1)"
if [[ -z "${RUN_ID}" ]]; then
  printf 'Could not find the submitted run ID in CLI output.\n' >&2
  exit 1
fi

uv run --project "${REPO_ROOT}" runpod-cli runs download "${RUN_ID}" --delete --output-dir "${OUTPUT_ROOT}"

printf '\nDownloaded marker: %s\n' "${OUTPUT_ROOT}/${RUN_ID}/outputs/hello-world.txt"
cat "${OUTPUT_ROOT}/${RUN_ID}/outputs/hello-world.txt"

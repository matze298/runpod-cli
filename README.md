# runpod-cli

A standalone CLI for building a local Python project wheel, installing it on a fresh Runpod Pod, running a command, retrieving outputs, and terminating the Pod. It has no dependency on the NFL research project.

## Install

Install the CLI into an isolated uv tool environment:

```bash
uv tool install .
```

This adds `runpod-cli` to your PATH. In this repository, use `uv run runpod-cli` to execute the checked-out version. Register an SSH public key on the Runpod account and select a digest-pinned image with compatible Python dependencies, SSH/SFTP, uv, and tar. A template is optional for public images; use one when you need template configuration or private registry credentials.

## Configure

Export environment variables directly, or set `RUNPOD_ENV_FILE` to the absolute path of a trusted dotenv file. Existing shell variables take precedence; command flags override their matching environment settings. Local environment variables are not forwarded to the Pod.

```bash
cp .env.runpod.example .env.runpod
export RUNPOD_ENV_FILE="$PWD/.env.runpod"
runpod-cli --help
```

| Variable | Flag | Default |
|---|---|---|
| `RUNPOD_API_KEY` | — | required |
| `RUNPOD_IMAGE` | `--image` | required, pinned by `@sha256:` |
| `RUNPOD_TEMPLATE_ID` | `--template-id` | optional; needed for template configuration or private registry credentials |
| `RUNPOD_GPU_TYPE` | `--gpu-type` | required |
| `RUNPOD_REMOTE_WORKDIR` | `--remote-workdir` | `/` |
| `RUNPOD_REMOTE_PYTHON` | `--remote-python` | `python` |
| `RUNPOD_REMOTE_UV` | `--remote-uv` | `uv` |
| `RUNPOD_REMOTE_STAGING_DIR` | `--remote-staging-dir` | `/runpod-cli-staging` |
| `RUNPOD_REMOTE_OUTPUT_DIR` | `--remote-output-dir` | `/runpod-outputs` |

Wheel installation uses `uv pip install --no-deps`, so the selected image must already contain the project's dependencies. Write command artifacts to the configured remote output directory.

```bash
runpod-cli submit --project-dir /path/to/project -- python -m example
```

## Manual integration check

To submit a small real workload and verify that output is downloaded, configure the CLI as described above, then run:

```bash
bash scripts/hello_world.sh
```

The script uses `RUNPOD_ENV_FILE` when set, or loads `.env.runpod` from this repository if that file exists. It uses `RUNPOD_IMAGE` and `RUNPOD_GPU_TYPE` from the shell or that file; otherwise it defaults to a digest-pinned Runpod base image and an RTX A4000 for a lightweight smoke test.
This creates a Runpod Pod and attempts to terminate it afterward, so it may incur charges. The script runs Python's standard library to print `Hello from Runpod!` and write `hello-world.txt` into the remote output directory. It downloads that file into a unique `runpod-output/manual-hello-world.*` directory and prints the downloaded contents.

## Resource discovery

Use a Runpod API key with the `catalog:read` scope:

```bash
runpod-cli get-gpus
runpod-cli get-gpus --cloud community --count 2
runpod-cli get-cpus --vcpus 8
runpod-cli get-gpus --json
```

The commands query the read-only Pod catalog and show resource IDs, hardware specifications, stock, and advertised hourly rates. CPU submission is not supported by this workflow.

## Inspect and diagnose

```bash
runpod-cli get-pods
runpod-cli get-pods --json
runpod-cli doctor --project-dir /path/to/project
```

`get-pods` lists existing Pod metadata without exposing container environment variables or SSH credentials. `doctor` checks local uv, project metadata, required settings, and read-only API access. Neither command creates, stops, or deletes Pods.

## Develop

This library requires Python 3.11 or newer. CI tests CPython 3.11, 3.12, 3.13, and 3.14.

```bash
uv run --script setup.py
uv run prek run --all-files
uv run pytest
```

Never commit API keys.

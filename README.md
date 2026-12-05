# runpod-cli

A standalone CLI for building a local Python project wheel, installing it on a fresh Runpod Pod, running a command, retrieving outputs, and stopping the Pod while retaining it for log inspection. It has no dependency on the NFL research project.

## Install

Install the CLI into an isolated uv tool environment:

```bash
uv tool install .
```

This adds `runpod-cli` to your PATH. In this repository, use `uv run runpod-cli` to execute the checked-out version. Register an SSH public key on the Runpod account and select a digest-pinned image with compatible Python dependencies, SSH/SFTP, uv, and tar. A template is optional for public images; use one when you need template configuration or private registry credentials.

## Configure

Export environment variables directly, or configure the CLI with a trusted dotenv file. Existing shell variables take precedence; command flags override their matching environment settings. Local environment variables are not forwarded to the Pod.

```bash
cp .env.runpod.example .env.runpod
chmod 600 .env.runpod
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

### API key permissions

Create a restricted API key with these scopes for `submit`:

- `pods:read` and `pods:write` — the CLI checks Pod status, creates the Pod, and stops it when finished. Pod write access can create billable resources, so use a dedicated key and disable or revoke it when it is no longer needed.

Also register an SSH public key with Runpod and keep its matching private key available locally. The CLI asks Runpod to inject the registered public key when it enables SSH using [`startSsh`](https://docs.runpod.io/api-reference-v2/pods/create-a-pod); the API key does not authenticate the CLI's SSH connection.

For other commands, grant only the additional access they use:

- `catalog:read` for `get-gpus` and `get-cpus`.
- `pods:read` for `get-pods`.
- `doctor` needs `catalog:read`, `pods:read`, and `authentication:read` to check the registered SSH key. If `RUNPOD_TEMPLATE_ID` is configured, it also needs `templates:read`.

Set these permissions when creating a restricted key on the [Runpod Credentials page](https://docs.runpod.io/get-started/credentials). Runpod documents the required scopes for [creating a Pod](https://docs.runpod.io/api-reference-v2/pods/create-a-pod), [reading Pod state](https://docs.runpod.io/api-reference-v2/pods/get-a-pod), and [reading the GPU catalog](https://docs.runpod.io/api-reference-v2/catalog/list-gpu-types). Keep the API key in a private dotenv file or a secret manager; never commit it.

Wheel installation uses `uv pip install --no-deps`, so the selected image must already contain the project's dependencies. Write command artifacts to the configured remote output directory.

```bash
runpod-cli submit --project-dir /path/to/project -- python -m example
```

After creating a Pod, the CLI prints a clickable Runpod console link. Submission waits for the Pod and SSH to become ready without a startup deadline by default, reporting elapsed wait time every 15 seconds. Set `--startup-timeout SECONDS` if you want an explicit limit. Workload stdout and stderr stream to the terminal and are also saved to `<output-dir>-logs/<pod-id>/stdout.log` and `stderr.log`. The CLI does not currently stream Runpod's platform startup logs. After the command finishes, it downloads the configured output directory and stops the Pod.

Detached submission and persistent artifact storage are follow-up work; see [Future work](docs/future-work.md).

## Manual integration check

To submit a small real workload and verify that output is downloaded, configure the CLI as described above, then run:

```bash
bash scripts/hello_world.sh
```

The script uses `RUNPOD_ENV_FILE` when set, or loads `.env.runpod` from this repository if that file exists. It defaults to a digest-pinned public Runpod base image and an NVIDIA RTX A4000; `RUNPOD_IMAGE` and `RUNPOD_GPU_TYPE` in the dotenv file or shell can override those defaults.
This creates a Runpod Pod, downloads its output, and stops the Pod afterward. The stopped Pod remains available for log inspection. GPU billing stops, but an attached Pod volume disk may continue to incur charges while the Pod is stopped and until it is terminated. Separately provisioned network volumes are billed independently and continue billing after Pod termination until deleted. The script runs Python's standard library to print `Hello from Runpod!` and write `hello-world.txt` into the remote output directory. It downloads that file into a unique `runpod-output/manual-hello-world.*` directory before stopping the Pod, then prints the downloaded contents.

## Resource discovery

Use a Runpod API key with the `catalog:read` scope to discover available resources:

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

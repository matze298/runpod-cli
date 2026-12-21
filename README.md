# runpod-cli

A standalone CLI for uploading a filtered Python source snapshot to a fresh Runpod Pod, running a project-defined bootstrap and workload, retrieving outputs, and stopping the Pod while retaining it for log inspection. It has no dependency on the NFL research project.

## Install

Install the CLI into an isolated uv tool environment:

```bash
uv tool install .
```

This adds `runpod-cli` to your PATH. In this repository, use `uv run runpod-cli` to execute the checked-out version. Register an SSH public key on the Runpod account and select a digest-pinned image with compatible Python dependencies, SSH/SFTP, uv, and tar. A template is optional for public images; use one when you need template configuration or private registry credentials.

For local development, install the locked environment and Git hooks with `uv run --script setup.py`.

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
| `RUNPOD_REMOTE_WORKDIR` | `--remote-workdir` | `/runpod-cli-project` |
| `RUNPOD_REMOTE_PYTHON` | `--remote-python` | `python` |
| `RUNPOD_REMOTE_UV` | `--remote-uv` | `uv` |
| `RUNPOD_BOOTSTRAP_SCRIPT` | `--bootstrap-script` | `<project-dir>/runpod_bootstrap.sh` |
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

The CLI uploads source files from `--project-dir`, excluding patterns in its project-root `.runpodignore`. On first submission, it creates that file with defaults for credentials, VCS metadata, virtual environments, caches, and generated outputs, then applies those defaults immediately. It never overwrites an existing file. `.runpodignore` uses gitignore-style patterns and is the sole source filter; review or customize the generated file before future submissions. Existing files are respected exactly and should exclude `.env*` and credential/key files. The API key environment variable is never forwarded to the Pod. Write workload artifacts to the configured remote output directory.

The project-root `runpod_bootstrap.sh` is the remote entrypoint for both submission modes. It runs with no arguments from the remote project directory through POSIX `sh`, and owns dependency setup and workload execution. `submit-attached` also supports `--bootstrap-script` or `RUNPOD_BOOTSTRAP_SCRIPT` to select another script. For uv-managed projects, a bootstrap can run `uv sync --locked --inexact --no-dev` followed by `uv run --locked --no-sync ...`. uv uses the environment selected by the image's `UV_PROJECT_ENVIRONMENT`, or creates `.venv` in the remote project directory. When an image's venv already has the locked dependencies, sync reuses them and installs the project source; `--inexact` preserves extra image packages. The default remote project directory is `/runpod-cli-project`.

The attached hello-world bootstrap passes an explicit interpreter to uv: `UV_PYTHON` takes priority, then an existing `UV_PROJECT_ENVIRONMENT/bin/python`, then the interpreter selected by `--remote-python`. This lets uv use the container's Python 3.12.3 when the project's `requires-python` range allows it, instead of downloading the exact `.python-version` pin of 3.12.16. Projects with exact runtime requirements should pin the matching interpreter in their image or bootstrap.

```bash
runpod-cli submit --project-dir /path/to/project --max-runtime-minutes 360
runpod-cli submit --project-dir /path/to/project --max-runtime-minutes 360 --watch
runpod-cli runs list-stored
runpod-cli runs status <run-id>
runpod-cli runs download <run-id> --delete
runpod-cli runs delete <run-id>
```

`submit` is detached and returns after the Pod has been created. `--watch` streams live stdout and stderr from Runpod's [Pod log stream](https://docs.runpod.io/api-reference-v2/pods/stream-pod-logs). Ctrl+C stops the local watcher; the run keeps going. The project must contain `runpod_bootstrap.sh`.

Configure `RUNPOD_API_KEY`, `RUNPOD_IMAGE`, `RUNPOD_GPU_TYPE`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, and `R2_BUCKET` in the shell or `RUNPOD_ENV_FILE`. The R2 bucket must be private and have a lifecycle rule expiring `runs/` objects after 30 days. The CLI uses per-object presigned URLs; the Pod does not receive the R2 account secret. `download --delete` verifies the archive, paths and SHA-256 values before extracting and deleting cloud objects.

V1 uses one presigned R2 `PutObject` URL, so input and result archives are limited to 4.995 GiB (R2's 5 GiB minus 5 MiB single-request ceiling). Multipart uploads are still missing; this is a transfer implementation limit, not a recommended run size.

The former SSH workflow remains available as `runpod-cli submit-attached`. It waits for the Pod, runs the bootstrap over SSH, downloads output, and stops the Pod for inspection. `scripts/hello_world.sh` uses this attached path because it demonstrates local output download.

## Detached runs

`submit` creates an ephemeral Runpod Pod with `restarts.policy=NEVER`, `restarts.terminateOnExit=true`, and `stopAt`. The Pod runner executes the project bootstrap as PID 1 and uploads `runs/<run-id>/result.tar.gz`, containing stdout, stderr, output files, and a checksummed manifest. Runpod terminates the Pod when the runner exits. `stopAt` bounds compute if it hangs.

![Detached run architecture showing the local CLI, generic cloud object storage, the Runpod entrypoint and native Pod lifecycle controls, and local MLflow replay](docs/assets/detached-run-architecture.svg)

The first backend is a private Cloudflare R2 Standard bucket, accessed through its S3-compatible API. Storage and requests have free allowances, and R2 has no egress charge. Actual charges depend on account usage and the current [R2 pricing](https://developers.cloudflare.com/r2/pricing/). Configure a lifecycle rule to expire `runs/` objects after 30 days; Cloudflare says expiry deletion can take up to 24 hours. [R2 object lifecycle](https://developers.cloudflare.com/r2/buckets/object-lifecycles/)

[Runpod's native lifecycle controls](https://docs.runpod.io/pods/pod-lifecycle) handle Pod shutdown. Create Pods with `restarts.policy=NEVER` and `restarts.terminateOnExit=true`. Runpod terminates the Pod when its main process exits, including after a failed workload. Finishing an SSH command leaves most template containers running, so the detached entrypoint must run the bootstrap and workload as the main process, upload results, then exit.

Set `stopAt` during creation as a deadline fallback for hangs, with time reserved for uploads. At the deadline Runpod stops the Pod and releases its GPU. Container-disk data can be lost, while an attached Pod volume can remain and incur storage charges. Use ephemeral disk for v1 and reconcile stopped Pods during later CLI use. No always-on service is required.

MLflow import is not included yet. A follow-up local `mlflow import <run-dir>` can replay flat metrics and parameters into localhost MLflow without giving the Pod access to the local tracking server. See the [implementation notes](docs/detached-runs.md) for current limits and remaining verification.

## Manual integration check

To submit a small real workload and verify that output is downloaded, configure the CLI as described above, then run:

```bash
bash scripts/hello_world.sh
```

The script uses `RUNPOD_ENV_FILE` when set, or loads `.env.runpod` from this repository if that file exists. It defaults to a digest-pinned public Runpod base image and an NVIDIA RTX A4000; `RUNPOD_IMAGE` and `RUNPOD_GPU_TYPE` in the dotenv file or shell can override those defaults.
This creates a Runpod Pod, downloads its output, and stops the Pod afterward. The stopped Pod remains available for log inspection. GPU billing stops, but an attached Pod volume disk may continue to incur charges while the Pod is stopped and until it is terminated. Separately provisioned network volumes are billed independently and continue billing after Pod termination until deleted. The repository's `runpod_bootstrap.sh` syncs the locked project environment, runs a standard-library hello-world command, and writes `hello-world.txt` into the remote output directory. The script downloads that file into a unique `runpod-output/manual-hello-world.*` directory before stopping the Pod, then prints the downloaded contents.

This is also the hands-on integration check for automatic bootstrap discovery, source upload, remote execution, output download, and Pod cleanup. Downstream repositories can provide their own `.runpodignore` and `runpod_bootstrap.sh` without changing the CLI.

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

## Template updates

This repository is generated from the [Python project template](https://github.com/matze298/py-project-template) with Copier. The `template-update` workflow checks for tagged template releases and opens a review pull request. Review generated changes and run project checks before merging.

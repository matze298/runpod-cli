# runpod-cli

A standalone CLI for submitting project-defined workloads to Runpod, storing their logs and outputs, and retrieving results after Pods shut down. It has no dependency on the NFL research project.

## Install

Install the CLI into an isolated uv tool environment:

```bash
uv tool install .
```

This adds `runpod-cli` to your PATH. In this repository, use `uv run runpod-cli` to execute the checked-out version. Select a digest-pinned image with Python and POSIX `sh`; the project bootstrap owns dependency setup.

For local development, install the locked environment and Git hooks with `uv run --script setup.py`.

## Configure

Export environment variables directly, or place settings in `.env` and `.env.runpod` in the current directory. The CLI loads both automatically, with `.env.runpod` overriding matching values from `.env`; variables already set in the shell take precedence over both. Use `--env-file PATH` or `RUNPOD_ENV_FILE` to select one file explicitly. Command flags override their matching environment settings. Local environment variables are not forwarded to the Pod.

```bash
cp .env.runpod.example .env.runpod
chmod 600 .env.runpod
runpod-cli --help
```

| Variable | Flag | Default |
|---|---|---|
| `RUNPOD_API_KEY` | — | required |
| `RUNPOD_IMAGE` | `--image` | required, pinned by `@sha256:` |
| `RUNPOD_GPU_TYPE` | `--gpu-type` | required |
| `R2_ACCOUNT_ID` | — | required |
| `R2_ACCESS_KEY_ID` | — | required |
| `R2_SECRET_ACCESS_KEY` | — | required |
| `R2_BUCKET` | — | fallback bucket for both storage configs |
| `R2_OUTPUT_BUCKET` | — | output bucket override |
| `R2_DATASET_BUCKET` | — | dataset bucket override |
| `RUNPOD_OUTPUT_STORAGE_PROVIDER` | — | `r2` |

### API key permissions

Create a restricted API key with these scopes for `submit`:

- `pods:read` and `pods:write` — the CLI checks Pod status, creates the Pod, and stops it when finished. Pod write access can create billable resources, so use a dedicated key and disable or revoke it when it is no longer needed.

For other commands, grant only the additional access they use:

- `catalog:read` for `get-gpus` and `get-cpus`.
- `pods:read` for `get-pods`.
- `doctor` needs `catalog:read` and `pods:read`.

Set these permissions when creating a restricted key on the [Runpod Credentials page](https://docs.runpod.io/get-started/credentials). Runpod documents the required scopes for [creating a Pod](https://docs.runpod.io/api-reference-v2/pods/create-a-pod), [reading Pod state](https://docs.runpod.io/api-reference-v2/pods/get-a-pod), and [reading the GPU catalog](https://docs.runpod.io/api-reference-v2/catalog/list-gpu-types). Keep the API key in a private dotenv file or a secret manager; never commit it.

The CLI uploads source files from `--project-dir`, excluding patterns in its project-root `.runpodignore`. On first submission, it creates that file with defaults for credentials, VCS metadata, virtual environments, caches, and generated outputs, then applies those defaults immediately. It never overwrites an existing file. `.runpodignore` uses gitignore-style patterns and is the sole source filter; review or customize the generated file before future submissions. Existing files are respected exactly and should exclude `.env*` and credential/key files. The API key environment variable is never forwarded to the Pod. Write workload artifacts to `/runpod-outputs`.

The project-root `runpod_bootstrap.sh` is the remote entrypoint. It runs with no arguments from the extracted project directory through POSIX `sh`, and owns dependency setup and workload execution. For uv-managed projects, a bootstrap can run `uv sync --locked --inexact --no-dev` followed by `uv run --locked --no-sync ...`. uv uses the environment selected by the image's `UV_PROJECT_ENVIRONMENT`, or creates `.venv` in the project directory. When an image's venv already has the locked dependencies, sync reuses them and installs the project source; `--inexact` preserves extra image packages.

The hello-world bootstrap passes an explicit interpreter to uv: `UV_PYTHON` takes priority, then an existing `UV_PROJECT_ENVIRONMENT/bin/python`, then the image's `python`. Projects with exact runtime requirements should pin a matching interpreter in their image or bootstrap.

```bash
runpod-cli submit --project-dir /path/to/project --max-runtime-minutes 360
runpod-cli submit --project-dir /path/to/project --max-runtime-minutes 360 --container-disk-gb 100
runpod-cli submit --project-dir /path/to/project --experiment baseline --watch
runpod-cli runs list-stored
runpod-cli runs status <run-id>
runpod-cli runs download <run-id> --delete
runpod-cli runs delete <run-id>
```

`submit` is detached and returns after the Pod has been created. `--watch` streams live container and system logs from Runpod's [Pod log stream](https://docs.runpod.io/api-reference-v2/pods/stream-pod-logs), then exits when the result archive is stored. Ctrl+C stops the local watcher; the run keeps going. The project must contain `runpod_bootstrap.sh`.

Configure `RUNPOD_API_KEY`, `RUNPOD_IMAGE`, `RUNPOD_GPU_TYPE`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, and `R2_SECRET_ACCESS_KEY` in the shell, `.env`, or `.env.runpod`. Set `R2_BUCKET` as a shared default, or use `R2_OUTPUT_BUCKET` and `R2_DATASET_BUCKET` for separate buckets. The R2 buckets must be private; configure a lifecycle rule for the output bucket to expire `runs/` objects after 30 days. The CLI uses per-object presigned URLs; the Pod does not receive the R2 account secret. `download --delete` verifies the archive, paths and SHA-256 values before extracting and deleting cloud objects.

V1 uses one presigned R2 `PutObject` URL, so input and result archives are limited to 4.995 GiB (R2's 5 GiB minus 5 MiB single-request ceiling). Multipart uploads are still missing; this is a transfer implementation limit, not a recommended run size.

## Detached runs

`submit` creates an ephemeral Runpod Pod with `restarts.policy=NEVER`, `restarts.terminateOnExit=true`, and `stopAt`. The Pod runner executes the project bootstrap as PID 1 and uploads `runs/<run-id>/result.tar.gz`, containing stdout, stderr, output files, and a checksummed manifest. Runpod terminates the Pod when the runner exits. `stopAt` bounds compute if it hangs.

![Detached run architecture showing the local CLI, generic cloud object storage, the Runpod entrypoint and native Pod lifecycle controls, and local MLflow replay](docs/assets/detached-run-architecture.svg)

The first backend is a private Cloudflare R2 Standard bucket, accessed through its S3-compatible API. Storage and requests have free allowances, and R2 has no egress charge. Actual charges depend on account usage and the current [R2 pricing](https://developers.cloudflare.com/r2/pricing/). Configure a lifecycle rule to expire `runs/` objects after 30 days; Cloudflare says expiry deletion can take up to 24 hours. [R2 object lifecycle](https://developers.cloudflare.com/r2/buckets/object-lifecycles/)

[Runpod's native lifecycle controls](https://docs.runpod.io/pods/pod-lifecycle) handle Pod shutdown. Create Pods with `restarts.policy=NEVER` and `restarts.terminateOnExit=true`. Runpod terminates the Pod when its main process exits, including after a failed workload, so the detached entrypoint runs the bootstrap and workload as the main process, uploads results, then exits.

Set `stopAt` during creation as a deadline fallback for hangs, with time reserved for uploads. At the deadline Runpod stops the Pod and releases its GPU. Container-disk data can be lost, while an attached Pod volume can remain and incur storage charges. Use ephemeral disk for v1 and reconcile stopped Pods during later CLI use. No always-on service is required.

MLflow import is not included yet. A follow-up local `mlflow import <run-dir>` can replay flat metrics and parameters into localhost MLflow without giving the Pod access to the local tracking server. See the [implementation notes](docs/detached-runs.md) for current limits and remaining verification.

## Repeatable experiments

Downstream projects can commit a `runpod.yaml` beside their source. It holds shared Pod settings and named experiments that point to project-owned training configs. The CLI passes the selected config path as `RUNPOD_EXPERIMENT_CONFIG`. The bootstrap and training program own the meaning of that YAML, so the same config can be used locally.

```yaml
defaults:
  image: runpod/base:2.1.1-ubuntu2404@sha256:c5838b70cc85d29ef1b30dce9482da51d20872767a5f92ff911d3df854b82f65
  gpu: NVIDIA RTX A4000
  container_disk_gb: 50
  max_runtime_minutes: 360
experiments:
  baseline:
    config: experiments/baseline.yaml
    dataset:
      provider: r2
      bucket: training-data
      prefix: nfl
      selector: v1/train.parquet
  larger-disk:
    config: experiments/baseline.yaml
    container_disk_gb: 100
```

Dataset and output storage have separate provider settings, both defaulting to `r2`. Dataset settings are optional per experiment; without one, the Pod run has no dataset transfer or dataset-specific metadata. An exact `selector` downloads one object; a selector ending in `/` downloads all nested files and keeps their paths relative to the selected prefix. The output bucket can differ from the dataset bucket. Dataset buckets can be set in the experiment YAML or through `R2_DATASET_BUCKET`; the output bucket is configured through `R2_OUTPUT_BUCKET`. Each falls back to `R2_BUCKET`. Files are staged on the Pod before bootstrap, with `RUNPOD_DATASET_PATH` pointing to the local staging directory. The CLI creates a temporary signed transfer manifest for the selected files; it does not snapshot dataset versions, so use immutable, versioned prefixes when repeatability matters.

CLI flags override the experiment profile, which overrides project defaults. `RUNPOD_IMAGE` and `RUNPOD_GPU_TYPE` fill compute settings when the project YAML omits them. Disk and runtime fall back to 50 GB and 360 minutes. `--container-disk-gb` is available on regular and experiment submissions. Experiment YAML and selected training config paths must be inside the project. The training config itself is passed through without interpretation.

Both `submit --experiment` and `doctor --experiment` select their experiment config file in this order: `--experiment-config PATH`, `RUNPOD_CONFIG` (including from the local dotenv file), then `runpod.yaml` in the project root. Relative paths are resolved against `--project-dir`. The experiment config file and the selected workload config must remain inside the project. A missing selected experiment config file is an error; the CLI does not fall back.

```bash
runpod-cli submit --experiment baseline --experiment-config configs/experiments.yaml
RUNPOD_CONFIG=configs/experiments.yaml runpod-cli doctor --experiment baseline
```

The hello-world profile points to `experiments/hello-world.yaml`, where the workload selects its output marker filename.

### Hello-world example

When run from this repository root, `--project-dir` defaults to the current directory and can be omitted. After configuring credentials and checking access with `doctor`, choose either submission form below. The first uses the named profile in `runpod.yaml`; the second supplies Pod settings directly without selecting a profile.

```bash
# Named experiment profile
uv run runpod-cli submit --experiment hello-world --watch

# Direct Pod settings
uv run runpod-cli submit --image 'runpod/base:2.1.1-ubuntu2404@sha256:c5838b70cc85d29ef1b30dce9482da51d20872767a5f92ff911d3df854b82f65' --gpu-type 'NVIDIA RTX A4000' --container-disk-gb 50 --max-runtime-minutes 15 --watch
```

In both cases, `runpod_bootstrap.sh` runs `examples/hello_world.py` with `experiments/hello-world.yaml`. The named profile selects that config explicitly; the direct command uses the bootstrap's default config path. The Python example prints the greeting and writes `outputs/hello-world.txt` under `RUNPOD_OUTPUTS`.

After submission, use the run ID printed by the CLI to download the output and delete the stored run:

```bash
uv run runpod-cli runs download <run-id> --delete
```

## Verify with hello-world

This check creates a real GPU Pod and uses R2, so it can incur compute and storage charges.

1. Copy the example settings and fill in the Runpod API key and R2 credentials. The example already selects a digest-pinned image and GPU type.

   ```bash
   cp .env.runpod.example .env.runpod
   chmod 600 .env.runpod
   $EDITOR .env.runpod
   ```

   The API key needs `pods:read`, `pods:write`, and `catalog:read`. Use a private R2 bucket and configure its `runs/` lifecycle rule as described above.

2. Load the settings and check local configuration and read-only API access:

   ```bash
   uv run runpod-cli doctor --project-dir "$PWD"
   ```

   Resolve any failed checks before submitting. `doctor` does not create a Pod or verify R2 by uploading an object.

3. Submit the repository's hello-world workload with either command from the previous section and keep the printed run ID.

4. Download the run using the printed run ID and confirm the output includes `Hello from Runpod!` and ends in `outputs/hello-world.txt`. Check the printed Pod ID in the Runpod console and confirm that Pod is terminated.

   ```bash
   uv run runpod-cli runs download <run-id> --delete
   ```

This checks source packaging, bootstrap discovery, Pod creation and shutdown, live log streaming, result upload/download, and remote deletion. Downstream projects can use their own `.runpodignore` and `runpod_bootstrap.sh`.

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

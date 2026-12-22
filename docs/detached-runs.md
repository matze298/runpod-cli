# Detached runs: implementation notes

See the [architecture](../README.md#detached-runs).

## Commands

```console
runpod-cli submit --max-runtime-minutes 360
runpod-cli submit --max-runtime-minutes 360 --watch
runpod-cli runs list-stored
runpod-cli runs status <run-id>
runpod-cli runs watch <run-id>
runpod-cli runs download <run-id>
runpod-cli runs download <run-id> --delete
runpod-cli runs delete <run-id>
```

`submit` returns after Runpod accepts the Pod. `--watch` streams live container and system logs, reconnecting after idle periods and checking R2 for the result archive. It exits when that archive is stored. Ctrl+C closes the local SSE stream and leaves the workload running. A later `runs watch` resumes by stored Pod ID. The result archive contains the complete stdout and stderr logs.

`download` streams the archive to a temporary file, validates its paths and run ID, and atomically extracts to a new `runpod-runs/<run-id>` directory. `--delete` removes the exact storage prefix only after successful validation and extraction. `runs delete` asks for confirmation and supports `--yes` for automation.

## Data flow

- The CLI packages the filtered source archive and bootstrap script, writes a `request.json` record, and stores the input bundle under `runs/<uuid>/input.tar.gz`.
- The CLI creates one Runpod Pod through REST v2 with `restarts.policy=NEVER`, `restarts.terminateOnExit=true`, a unique name, and a future RFC 3339 `stopAt`.
- The Pod command embeds one presigned R2 GET URL for the input and one PUT URL for the result. The account S3 keys and Runpod API key stay on the operator's machine. The URLs are scoped to one object and expire after the configured runtime plus a 30 minute upload grace period.
- The Pod runner validates and unpacks the input, runs `runpod_bootstrap.sh` as PID 1, streams stdout and stderr to both the container log API and local spool files, and gathers `/runpod-outputs`.
- When the workload exits or reaches its runtime deadline, the runner creates `result.tar.gz` with the exit code, timeout flag, and completion time. It retries the single object PUT up to three times, then exits. Runpod terminates the Pod after the runner exits. `stopAt` is the fallback if the runner hangs.
- The result object is the completion signal. The request record retains the Pod ID and submission details so the CLI can list, watch, and report Pod status.

## Configuration and retention

Set `RUNPOD_API_KEY`, `RUNPOD_IMAGE`, `RUNPOD_GPU_TYPE`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, and `R2_BUCKET` in the shell or selected dotenv file. `R2_OUTPUT_BUCKET` and `R2_DATASET_BUCKET` can select separate buckets and each falls back to `R2_BUCKET`. `RUNPOD_OUTPUT_STORAGE_PROVIDER` defaults to `r2`. The Pod image must be digest pinned, include Python, POSIX `sh`, and support overriding the container command with `args`.

### Cloudflare R2 setup

V1 uses Cloudflare R2 through its S3-compatible API. Create a private bucket, then create an R2 S3 API token with **Object Read & Write** scoped to that bucket. The CLI needs object read/write/list for request records, presigned input/result URLs, run listing, and deletion. Set the token's Access Key ID and Secret Access Key as `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY`; set the Cloudflare account ID as `R2_ACCOUNT_ID` and the bucket name as `R2_BUCKET`. `R2Storage.from_environment()` builds `https://<account-id>.r2.cloudflarestorage.com` with the S3 region set to `auto`.

Configure an R2 lifecycle rule for the `runs/` prefix to expire objects after 30 days. Explicit download-and-delete removes objects sooner. R2 lifecycle deletion is asynchronous and may take up to 24 hours after expiry. Storage and requests have free allowances and R2 has no egress charge; actual charges depend on account usage and [current R2 pricing](https://developers.cloudflare.com/r2/pricing/). Cloudflare's [S3 API setup](https://developers.cloudflare.com/r2/get-started/s3/) documents the token and endpoint steps.

`StorageProvider` defines the object operations used by both dataset and output workflows. `RunStorage` implements them for S3-compatible clients, and `R2Storage` supplies Cloudflare endpoint and credential configuration. Dataset source settings and output storage settings are separate; both currently default to R2.

The single `PutObject` path is limited to 5 GiB minus 5 MiB (4.995 GiB) per input bundle or result archive. That matches Cloudflare's documented single-request ceiling; the value is not an extra workload cap. Larger results need multipart upload orchestration, such as scoped temporary credentials or presigned URLs for each part, plus abort and expiry handling. [R2 limits](https://developers.cloudflare.com/r2/platform/limits/)

## Validation and remaining work

The local CLI suite covers create payloads, ambiguous create reconciliation by exact Pod name, SSE decoding and reconnect headers, object-prefix deletion, unsafe paths, and destination conflicts. Ruff, ty, and the CLI suite pass. The inline remote runner is syntax checked locally.

### Detached Runpod and R2 smoke test

This check starts billable GPU compute. Use a disposable project and a private R2 bucket with the `runs/` 30 day lifecycle rule configured. Set the required environment variables above, and ensure the selected image is digest pinned and supports the CLI's command override. Make the project's `runpod_bootstrap.sh` write a small known file to `/runpod-outputs/smoke-test.txt` containing `detached-run-ok`.

From that project directory, submit and watch the short workload:

```console
runpod-cli submit --project-dir . --max-runtime-minutes 15 --watch
```

Copy the run ID from the `Submitted detached run <run-id>` line. Once the watcher exits, check `runpod-cli runs status <run-id>` reports `COMPLETE`, then download and delete the remote objects:

```console
runpod-cli runs download <run-id> --output-dir ./smoke-results --delete
```

Confirm `./smoke-results/<run-id>/smoke-test.txt` contains the expected text, the downloaded logs include the bootstrap output, and the `runs/<run-id>/` prefix is empty in R2. Verify the Pod is terminated in Runpod after the runner exits. Separately inspect the bucket lifecycle rule; do not wait 30 days to validate it.

To test `runs delete` separately, use another completed run and run `runpod-cli runs delete <run-id> --yes`, then confirm its prefix is empty in R2.

This smoke test has not yet been run. It must also cover a failing bootstrap and a hanging workload stopped at `stopAt`; test those separately with disposable runs and short deadlines.

## Remaining work

- Run the real Runpod/R2 smoke test above, including failed bootstrap, workload timeout, remote shutdown, download, and deletion cases.
- Add multipart transfers if inputs or results need to exceed 4.995 GiB.
- MLflow integration is not implemented. The server is localhost-only, so a Pod cannot report to it directly. A local post-download import command can be designed if project-generated MLflow files need replaying.

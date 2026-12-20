# Detached runs implementation plan

Proposed MVP for one operator. See the [architecture](../README.md#planned-detached-runs).

## Goal

Submit a workload, let it continue after the local CLI exits, then download its logs and outputs after the Pod has shut down. Delete cloud results on successful retrieval, with a 30-day R2 lifecycle expiry as a forgotten-results fallback.

## Architecture choices

- Use an ephemeral Runpod Pod. Set `restarts.policy=NEVER`, `restarts.terminateOnExit=true` and a future RFC 3339 `stopAt` when creating it. The entrypoint runs as PID 1, uploads the final result archive, and exits. Runpod terminates the Pod after exit. The deadline stops compute if the entrypoint hangs. A deadline stop can discard unuploaded container-disk data.
- Stage the filtered source archive and bootstrap script to a private R2 Standard bucket. The Pod downloads its inputs and uploads its completed results through short-lived, run-scoped credentials. Keep the operator's Runpod API key and R2 parent credentials on the local machine.
- Use one object per run for the final results, `runs/<id>/result.tar.gz`. Include stdout, stderr, output files, and a manifest with exit code, timestamps, file sizes and SHA-256 digests. Object publication is the completion signal. Keep a small `request.json` and Pod binding record beside it for listing and status.
- The diagram stays provider-neutral. Implement directly against R2's S3 API for v1. Add a provider abstraction only when a second backend is needed.
- Configure an R2 lifecycle rule for `runs/` to expire every object after 30 days. Cloudflare says expired objects are typically removed within 24 hours. Explicit deletion after successful download removes a run sooner. [R2 lifecycle behavior](https://developers.cloudflare.com/r2/buckets/object-lifecycles/)

## Commands for v1

```console
runpod-cli submit --max-runtime 6h
runpod-cli submit --max-runtime 6h --watch
runpod-cli runs list
runpod-cli status <run-id>
runpod-cli download <run-id>
runpod-cli delete <run-id>
```

`status` reads the result object and, while it is absent, checks the bound Pod through Runpod's API. `download` verifies the archive before extracting to a new local run directory. `delete` removes only that run's R2 prefix and requires confirmation. `download --delete` can combine verified retrieval with deletion.

`submit` is detached by default and returns after the run is accepted and launched. `--watch` polls status and tails the run's stdout and stderr spool files over SSH. Ctrl+C closes the local SSH and polling sessions without signalling the remote workload. The run continues and can be watched again by ID. The same logs are included in the final archive. This avoids periodic cloud log uploads. No resumable downloads, batch operations, dashboard or automated MLflow import in v1. A future `mlflow import <local-run-dir>` can replay structured metric files to localhost MLflow without coupling tracking outages to run completion or artifact deletion.

## Implementation tasks

### 1. Verify provider behavior

Check [Runpod Pod lifecycle](https://docs.runpod.io/pods/pod-lifecycle), the REST v2 create endpoint, and the available SDK fields. In a disposable, low-cost run, verify the exit policy, deadline, Pod state lookup, and actual disk defaults.

Confirm clean and failed main-process exits both terminate the Pod. Confirm `stopAt` stops a hanging Pod and releases GPU billing. Confirm Runpod-injected SSH remains available to `--watch` while the entrypoint supervises the workload. Check permissions for create, read and terminate. Configure and inspect the R2 lifecycle rule. Record observed states and cleanup timing. Do not start implementation on assumptions about silently ignored lifecycle fields.

### 2. Add the remote entrypoint and storage flow

Add a small versioned runner image or another repeatable image build that can execute the project bootstrap as PID 1 and keep the Runpod-injected SSH service available to `--watch` while the workload runs. Keep transfer dependencies independent of project dependencies.

The CLI uploads the filtered input bundle and request record before Pod creation. The Pod receives a short-lived input-read and result-write credential scoped to its run prefix. Reject credentials that expire before the requested runtime plus upload grace period.

The entrypoint verifies and safely unpacks inputs, runs the existing bootstrap, captures stdout and stderr to spool files for SSH tailing, and gathers configured outputs. On both success and nonzero workload exit, it builds the final archive, calculates the manifest digests, and uploads the archive with bounded retries. Exit PID 1 after the upload attempt. A failed upload leaves no completion object and the run is reported as incomplete. Do not add heartbeat or log-chunk uploads.

Set `stopAt` later than the workload deadline by a fixed upload grace period. On the workload deadline, send TERM to the process group, then KILL after 30 seconds. Use container disk only. Test a successful run, failed workload, hung workload and interrupted upload with local fixtures and a fake object-store client.

### 3. Add detached submission and retrieval commands

Extend submission to validate R2 and lifecycle configuration before creating a Pod. Generate a UUID run ID, save the request and input bundle, create the Pod once with both native lifecycle controls, persist its Pod ID, then return the run ID and console link. Reconcile an ambiguous create by the exact unique Pod name. Never make a blind second create.

Implement `runs list`, `status`, `download` and `delete` against the request record, Pod API and one result object. Validate archive paths and checksums before publishing a local directory. Do not delete remote results after failed verification. Require a complete archive for automatic deletion. Restrict explicit deletion to the exact run prefix. Handle paginated object deletion and report partial errors.

Keep the existing attached submission path working. Test lost create responses, disconnected clients, archive corruption, path traversal, destination conflicts, failed deletion, expired credentials and neighboring runs.

### 4. Add optional offline MLflow import and release checks

A project may write flat parameters and timestamped metrics JSON alongside its outputs. Add `mlflow import <local-run-dir>` only after the storage flow works. Use the local MLflow tracking URI, preserve metric steps and timestamps, tag with the run ID, and make retries safe. No remote Pod needs access to localhost MLflow.

Run `uv run pytest tests/runpod_cli`, `uv run ruff check`, `uv run ty check` and the repository's `prek` checks. For a bounded live smoke test, submit a short hello-world run, disconnect after acknowledgement, retrieve it from a fresh CLI process, verify logs and output, delete it, and confirm the Pod is terminated and the exact R2 prefix is empty. Test expiry behavior in a disposable prefix or bucket without waiting 30 days by using a temporary short lifecycle rule.

## Risks and boundaries

- A Pod, host or network failure before the final archive upload can leave no retrievable output. The deadline bounds compute and the retention rule bounds stored objects. This MVP does not checkpoint training progress.
- R2 lifecycle deletion is asynchronous and may occur up to about 24 hours after the 30-day expiration.
- A large result archive needs multipart upload support. Incomplete multipart uploads must be cleaned up by R2 lifecycle rules.
- R2 is the only implemented provider in v1. S3 compatibility is an implementation detail, not a promise that every provider is supported.

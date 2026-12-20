# Detached runs implementation plan

Proposed, December 2026. See the [architecture](../README.md#planned-detached-runs). Implement in order. Each task includes its own tests under `tests/runpod_cli/`. Keep the existing attached workflow and its stop-for-inspection semantics intact.

## 1. Verify the Runpod contract

Use the [Pod lifecycle guide](https://docs.runpod.io/pods/pod-lifecycle) and [REST v2 create endpoint](https://docs.runpod.io/api-reference-v2/pods/create-a-pod). Verify the following request fragment with a disposable, low-cost Pod before relying on it. Generate a future RFC 3339 timestamp at submission time.

```json
{
  "restarts": {"policy": "NEVER", "terminateOnExit": true},
  "stopAt": "2030-01-01T12:00:00Z"
}
```

- Check the installed SDK against these fields. Add a detached REST v2 adapter alongside `sdk.py` if needed. Send both controls in the create request. Never fall back to an unbounded Pod. Read back the policy, deadline and disk configuration. Require Pod read/write permissions and verify termination permissions for cancellation.
- Use unlocked, unqueued standalone Pods. Locks can block scheduled stops. Exclude Instant Clusters. Confirm the image starts the intended command as PID 1 and provisions no persistent volume, including template defaults. Reject unsupported configurations.
- Prove clean and nonzero exits terminate without restarting. Separately hang PID 1 and verify the deadline stops compute. Runpod documents a typical delay of up to about 90 seconds. Record observed states, storage charges and how absence is reported. Terminate any remaining test Pod from the console.

## 2. Define records and storage

Add `run_records.py` and a provider-agnostic S3-compatible `storage.py`. Use a private Cloudflare R2 Standard bucket first because its S3 API fits the abstraction, downloads have no egress fees, and storage and requests include free allowances. Remove stored objects after verified download to keep retained storage within those allowances. Use UUID4 hex run IDs. Configure a bucket lifecycle rule on `runs/` to expire every object after 30 days. Cloudflare says expired objects are typically removed within 24 hours, so set expectations as 30 days plus up to a day for lifecycle processing. The operator's `--delete` path remains immediate. Each JSON record includes schema_version 1 and run_id. Store timestamps in UTC. The bucket is the registry for a fresh CLI installation.

| Key under runs/&lt;id&gt;/ | Writer | Contents |
| --- | --- | --- |
| request.json | CLI | Project, image, GPU, source digest, creation time, workload deadline, stopAt |
| binding.json | CLI | Pod ID and unique Pod name derived from run ID |
| input/ | CLI | Filtered source archive and bootstrap |
| data/started.json | Entrypoint | Start time and Pod ID |
| data/logs/{stdout,stderr}/00000000.part | Entrypoint | Raw chunks numbered independently per stream |
| data/artifacts/ | Entrypoint | Regular output files including optional tracking files |
| data/manifest.json | Entrypoint | Outcome, exit code, end time and array of relative paths, byte counts and SHA-256 digests |

Reuse the source filter. Supply short-lived signed reads for exact input objects and [temporary R2 credentials](https://developers.cloudflare.com/r2/api/s3/temporary-credentials/) restricted to the run's data prefix. Verify expiry covers upload grace before provisioning. Use supported secret injection and redact launch configuration. Never include secrets in source archives, records, logs or command arguments. Keep operator keys local. Verify actual prefix isolation and multipart access against a disposable bucket. Treat project code as trusted within its run.

Test pagination, expired credentials, multipart retries, invalid schema versions and cross-run access denial. Clean up abandoned multipart uploads after the maximum supported lifetime. Keep completed results until explicit deletion.

## 3. Package the job entrypoint

Add a versioned runner image and `entrypoint.py` with transfer dependencies independent of the project's environment. Support compatible images only. No SSH daemon or persistent keepalive process is needed.

1. Fetch the staged inputs, verify digests, unpack safely and create the configured work and output directories. Publish started.json. Capture setup errors too.
2. Run the existing bootstrap with sh in its own process group. Drain both streams concurrently to local spool files. Upload numbered chunks every 30 seconds or 1 MiB with bounded retry. Keep network waits off the output readers.
3. Count provisioning against --max-runtime. At the workload deadline send TERM, then KILL after 30 seconds. Reserve ten additional minutes before stopAt for shutdown and upload. Display both deadlines. Abort retries before stopAt.
4. Flush logs and upload regular files even after failure. Publish the manifest last with succeeded, failed or timed_out. Exit PID 1 with the workload status or a distinct transfer failure. On incomplete upload leave the manifest absent. Runpod may destroy all remaining local bytes.

Test with a local container, fake storage and controllable time. Cover both exit codes, noisy streams, hung descendants, failed setup and interrupted upload. Assert the container exits and never publishes a false completion marker.

## 4. Wire submission and recovery

Extend `cli.py`, `submission.py`, `runner.py` and `diagnostics.py`. Validate configuration, positive runtime and credential lifetime before spending money. Persist the request, print the run ID, stage inputs and create the Pod once. Persist the binding and verify lifecycle controls before reporting submission. Distinguish accepted from started. Return without waiting for SSH or training.

On ambiguous creation, reconcile by exact unique name and request metadata. Never issue a blind second create or terminate by partial name. Report uncertainty if no unique match exists. On a confirmed policy mismatch terminate immediately and report any cleanup failure. Test lost responses and laptop disconnects at each boundary.

Implement runs list, status, logs --follow and cancel. Combine execution outcome, manifest completeness and provider state independently. Drain log chunks in order. Missing Pod plus missing manifest means incomplete. An API error means unknown. Warn before cancellation discards unflushed data. On status or download offer termination of a confirmed stopped, bound Pod. Never resume automatically because stopping clears stopAt.

## 5. Retrieve and delete

Add `retrieval.py` and CLI commands. Stage under the destination filesystem. Reject traversal, absolute paths, links, duplicate paths and collisions. Verify every manifest entry before atomic publication to runpod-output/&lt;id&gt;/. Include metadata and reconstructed logs. Reverify existing directories on retry. Allow explicit --partial recovery without automatic deletion.

For --delete require a complete verified download, successful requested import and confirmed Pod termination. Remove inputs, outputs and unfinished multipart uploads under the exact run prefix. Check per-object errors, paginate and verify emptiness. Keep request metadata until last for retry. Provide confirmed standalone delete for abandoned inputs or unwanted partial runs after resolving compute state.

Test corrupted bytes, interrupted downloads, partial delete failures, destination conflicts and a neighboring run that must remain untouched.

## 6. Replay into localhost MLflow

Add optional `tracking.py` and a small producer example. Workloads opt in by writing tracking/params.json (flat string map) and tracking/metrics.jsonl under the output directory. Each line contains key, finite value, epoch-millisecond timestamp and integer step. Preserve plain logs separately.

Use [MlflowClient](https://www.mlflow.org/docs/latest/api_reference/python_api/mlflow.client.html) locally. Support mlflow import &lt;local-run-dir&gt; and download &lt;id&gt; --mlflow --delete. Serialize imports, find or create by runpod.run_id tag, compare existing params and metric histories, replay missing events with original steps and timestamps, then record outcome. Reject conflicting events or ambiguous matches. Keep large artifacts on local disk. Missing tracking files or an unreachable server must prevent automatic deletion.

Test repeat imports and recovery after partial writes against a temporary tracking store. Verify metric history, tags and failed runs. No inbound laptop access is needed.

## 7. Release checks

Run `uv run pytest tests/runpod_cli`, `uv run ruff check` and `uv run ty check`. Keep paid checks separate from CI. Extend the manual hello-world example with a bounded detached smoke test. Disconnect after acceptance, recover from another checkout, verify termination and file contents, replay twice, then delete. Check for residual Pods, disks, objects and multipart uploads. Repeat with failed training and a hung entrypoint. Record costs and cleanup timing. Update the README with actual supported commands only after these checks pass.

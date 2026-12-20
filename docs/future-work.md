# Follow-up: detached runs and persistent outputs

> The [detached runs plan](detached-runs.md) supersedes the storage and lifecycle proposals below. These notes are historical.

The first version keeps `runpod-cli submit` attached until the remote command finishes. It downloads the configured logs and artifacts to the local machine, then stops the Pod. Detached submission and persistent Runpod storage are follow-up work.

## Proposed detached workflow

- `submit --detach` starts the remote command, returns a stable run ID and the Pod's Runpod console link, and exits without waiting for the workload to finish.
- `status`, `attach`, `logs`, `stop`, and `artifacts download` operate on a run ID so users can return to a run later.
- The run wrapper records stdout, stderr, exit status, and a manifest of output files. Attached runs stream output and save it locally; detached runs retain it until retrieval.

## Persistence choices

- A Pod volume disk mounted at `/workspace` keeps outputs across stop and restart, but is deleted when the Pod is terminated. Use this when users only need to stop a run and retrieve its files later from the same Pod.
- A network volume survives Pod termination and can be attached to a later Pod in the same data center. Use this when users need the data to outlive the compute Pod.
- Container-disk paths such as `/runpod-outputs` are temporary and must not be used for outputs that need to survive stopping a Pod.

Persistent storage is billed while retained, so the CLI should show the selected storage and its cost implications before creating the Pod. For exact current rates and lifecycle details, see [Runpod storage pricing](https://www.runpod.io/pricing) and [Runpod's storage lifecycle guide](https://www.runpod.io/blog/where-did-my-files-go-a-straight-guide-to-runpod-storage).

External artifact destinations such as S3-compatible storage or Google Drive can be considered later. Any detached upload design must avoid sending long-lived provider credentials to the Pod; prefer short-lived, narrowly scoped upload access.

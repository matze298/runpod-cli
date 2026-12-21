# Agent instructions

## Project context

- Purpose: standalone CLI for submitting project-defined workloads to Runpod Pods.
- Architecture: the CLI packages filtered project source, provisions ephemeral Runpod Pods, runs project bootstraps as the Pod entrypoint, and stores outputs for later retrieval.
- Data and security: local API credentials stay on the operator's machine. Workload source and output selection are project-controlled.

## Project structure and documentation

- Keep the repository-root `README.md` concise and useful to both users and developers: explain what the project does, how to install and use it, and how to work on it.
- In workspace mode, put package-specific behavior and implementation details in that package's root-level `README.md`; link to it from the root README when useful.
- Put importable code in `src/<package_name>/`. In workspace mode, each package lives at the repository root in `<package_name>/` and owns its `pyproject.toml`, source, matching test tree, and README.
- Keep this file generic. Add only policies and architecture that are specific to this project.

## Development

- Use uv to manage the environment and dependencies. Update `pyproject.toml` first and use uv to update `uv.lock`; do not edit the lockfile by hand.
- Use type hints, Ruff, and ty. Keep intentional Ruff and ty suppressions inline beside the affected code with a short reason; avoid broad ignores that hide unrelated findings.
- Use Google-style docstrings for public functions and classes.
- Use pytest for behavior implemented by this project. Mirror source paths under `tests/`, prefer fixed local fixtures at external boundaries, and do not test third-party or standard-library behavior.
- Structure behavior tests with separate `# GIVEN`, `# WHEN`, and `# THEN` comments; keep each comment concise and specific.
- Keep comments concise and focused on why the code or decision needs explanation.
- Prefer tests of this project's behavior over tests that restate dependency behavior.
- Run `uv run prek run --all-files`, `uv run pytest --cov`, and `uv lock --check` before committing.
- Run `uv run import-linter lint` when changing imports; in application mode, prefix it with `PYTHONPATH=src`.
- Use `uv tree` to inspect resolved dependencies. Declare direct runtime imports in the owning project's dependencies.
- Keep Import Linter contracts and workspace cycle checks aligned with the package structure and allowed dependency direction.
- Keep generated artifacts, credentials, downloaded datasets, and private model files out of Git.
- Do not merge template update PRs automatically; review their diff and run project checks first.

## Project architecture

The standalone CLI uploads a filtered source snapshot, provisions an ephemeral Runpod Pod, executes the project's bootstrap script, stores results, and relies on Runpod's native lifecycle to shut down the Pod. Keep Runpod API calls under `runpod/`, storage and archive operations under `storage/`, user-facing commands in `cli.py` and `detached/`, and shared submission preparation in `submission.py`.

## Runpod data and credentials

Keep API and object-storage credentials in private dotenv files or a secret manager. Never forward local credentials to the Pod. Treat project source and output archives as user data and keep local credentials and generated outputs excluded by `.runpodignore` and `.gitignore`.

## Local workflow

The Copier template owns project configuration, CI, dependency updates, and generic setup. Keep CLI-specific usage in `README.md` and design notes in `docs/`.

Do not commit Superpowers planning documents. Keep plans, specs, and progress notes under `docs/superpowers/` and `.superpowers/` local and untracked.

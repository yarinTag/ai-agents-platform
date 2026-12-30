# CLI — Developer Workflow-as-Code (`cli/`)

Developer CLI for scaffolding, validating, syncing, and triggering workflows and
regression suites from local Git-tracked `.agents-platform/` directories.

## Modules

- `cli/__init__.py` — Package version (`__version__`).
- `cli/commands_init.py` — `init_workspace(target_dir, *, force=False)` scaffolds
  `.agents-platform/config.yaml`, `workflows/triage.yaml` (deterministic `script.run` +
  read-only `workspace` matching `regression/planner.py`, with substitution comments),
  `workflows/pr-review.yaml` (with agent substitution comments), and
  `regression/suite.json` with path-containment checks and no-overwrite protection.
- `cli/commands_sync.py` —
  - `validate_workspace(target_dir)` validates `.agents-platform/workflows/*.yaml`
    using `workflows.parser.WorkflowParser.from_yaml` and
    `workflows.parser.validate_workflow_definition`, validates
    `.agents-platform/regression/*.json` using `regression.definitions` strict
    Pydantic contracts (`Suite`, `Environment`, `DatasetContract`,
    `ImpactMappingContract`), and rejects secrets in `config.yaml`.
  - `sync_workspace(...)` runs `validate_workspace` fail-closed before any HTTP call,
    then pushes workflows (`/api/v1/workflows`) and regression suites
    (`/api/v1/regression/suites`) with CAS `expected_revision` checks.
  - `run_remote(...)` triggers workflows (`/api/v1/workflows/{id}/execute`) or
    regression suites (`/api/v1/regression/suites/{id}/runs`) with an
    `Idempotency-Key` header and optional SSE event streaming.
- `cli/main.py` — `argparse` entrypoint `app(argv=None) -> int` for
  `init`, `validate`, `sync`, and `run`.

## Security Guarantees

1. **No Secrets in Config Files**: `config.yaml` stores only `server_url` and
   `department_id` placeholders. `validate_workspace` fails if secret keys are
   present. Authentication requires `AGENTS_PLATFORM_TOKEN`.
2. **Never Log Tokens**: Bearer tokens are never written to stdout, stderr,
   sync reports, or sanitized error messages.
3. **Path Containment**: Scaffolding and validation resolve paths strictly
   inside the target workspace and reject symlinks and `..` traversal.
4. **Fail-Closed Validation & CAS Sync**: `sync_workspace` aborts before making
   HTTP requests if local validation fails, and uses `expected_revision` to
   prevent silent concurrent overwrites.
5. **URL, Path ID & Token-Exfiltration Guards**: `_normalize_server_url` rejects
   embedded credentials, query strings, fragments, and non-loopback `http://` URLs
   (requiring `https://` outside `localhost`, `127.0.0.1`, and `::1`). All remote
   path IDs (`target_id`, workflow `id`, suite `object_id`, execution `id`,
   `run_id`) must match `^[A-Za-z0-9._-]{1,128}$` (rejecting `.`/`..` segments) and
   are percent-encoded with `urllib.parse.quote(..., safe="")`. `cli/main.py`
   refuses to send `AGENTS_PLATFORM_TOKEN` to a non-loopback `server_url` loaded
   only from repo-local `.agents-platform/config.yaml`; `--server-url` or
   `AGENTS_PLATFORM_URL` must be specified explicitly.

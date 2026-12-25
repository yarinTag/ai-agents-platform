# AGENTS.md - AI Regression Platform Domain (`poc/regression/`)

## 1. Mission & Boundaries

`poc/regression/` contains pure, deterministic domain logic for the **AI Regression Platform**:
- Authoring contracts, canonical JSON serialization, and SHA-256 digests (`definitions.py`, `enums.py`).
- Frozen plan admission and workflow DAG binding (`admission.py`, `planner.py`).
- Pluggable, bounded, fail-closed test output adapters (`adapters/`).
- Evidence normalization, attempt aggregation, and recovery classification (`results.py`).
- Baseline comparison, cohort matching, and flakiness detection (`comparison.py`).
- Deterministic quality gate evaluation with time-bound waivers (`quality_gates.py`).
- Impact-based test selection with fail-closed full-suite fallback (`impact.py`).
- AI agent/workflow golden datasets and repeated sampling cohorts (`ai_benchmark.py`).
- Failure fingerprinting and bounded 6-role agentic triage/remediation contracts (`agentic_triage.py`).

This package MUST NOT import FastAPI, SQLite/psycopg2 drivers, or perform direct network/filesystem execution. All persistence flows through `poc/storage/regression_port.py` and all execution flows through `WorkflowEngine` / `script.run` / opt-in Runner.

## 2. Module Inventory

| Module | Responsibility |
| --- | --- |
| `enums.py` | Canonical `RunStatus`, `RunVerdict`, `CaseVerdict`, `AdapterKind`, `FailureClass`, `GateVerdict`, `TriggerKind`, `TriageRole`, `TriageStatus`, `ArtifactKind` |
| `definitions.py` | Strict Pydantic v2 contracts (`Environment`, `Case`, `Gate`, `Suite`, `Preview`, `RunRequest`, `WaiverContract`, `BaselineContract`, `ImpactMappingContract`, `DatasetContract`, `TriageRequest`), `canonical()`, `digest()` |
| `admission.py` | Plan verification, idempotency fingerprinting, preflight checks, and `AdmittedRun` construction |
| `planner.py` | 1:1 `workflow_binding()`, subset selection validation, parallelism & resource-lock plan compilation |
| `adapters/` | Bounded parsers (`base.py`, `json_adapter.py`, `junit_adapter.py`, `api_adapter.py`, `playwright_adapter.py`, `visual_adapter.py`, `database_adapter.py`, `performance_adapter.py`, `security_adapter.py`) |
| `results.py` | `Result`, `AttemptEvidence`, `normalize()`, case/run verdict aggregation, recovery triggers |
| `comparison.py` | Baseline vs candidate diffs, cohort verification, flake metrics, quarantine checks |
| `quality_gates.py` | `Performance`, `AISample`, `evaluate()` with deterministic `decision_sha256` and waivers |
| `impact.py` | Git diff analysis, path/module mapping, confidence scoring, fail-closed full-suite fallback |
| `ai_benchmark.py` | Golden dataset versioning, model/prompt/workflow matrix, `pass@k`, variance, Online Evaluation bridge |
| `agentic_triage.py` | Deterministic failure fingerprinting, 6-role authority matrix, cycle/budget caps, no-progress detection |

## 3. Invariants

1. Every contract uses `ConfigDict(strict=True, extra='forbid')`.
2. Adapter inputs are strictly bounded (`MAX_BYTES = 131072`) and reject XML DTDs/entities, duplicate JSON keys, and path traversal.
3. Unconfirmed cleanup or uncertain external effects ALWAYS yield `BLOCKED`.
4. Security failures on any attempt ALWAYS fail the gate; missing baselines or undersized cohorts ALWAYS yield `INCONCLUSIVE`.
5. Keep every file under 500 physical lines. Update this `AGENTS.md` and the root `AGENTS.md` in the same task whenever contracts change.

See [ADR: AI Regression Platform](../../docs/architecture/adr-regression-platform.md).

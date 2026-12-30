"""Workspace scaffolding for `.agents-platform/` Workflow-as-Code definitions."""
from pathlib import Path

_CONFIG_TEMPLATE = """# AI Agents Platform Developer CLI configuration.
# Never commit or store API tokens or secrets in this file.
# Set AGENTS_PLATFORM_TOKEN in your environment instead.
# Substitute your org/department IDs and workflow/agent/connector IDs before `sync`.
server_url: "http://127.0.0.1:8000"
department_id: "dept-default"
"""

_TRIAGE_WORKFLOW_TEMPLATE = """# Before running `agents-platform sync`:
# - Replace `agent_id: default-agent` with an authorized agent ID in your org/department.
# - Replace `workspace.connector_id`, `workspace.repository`, and the pinned 40-hex
#   commit SHA in `workspace.ref` with your governed GitHub connector and target repo.
# - After syncing this workflow, update `regression/suite.json`'s `workflow_id`
#   (and `workflow_revision`) to match the server-assigned workflow ID.
id: triage
name: Issue Triage
description: Deterministic script.run workflow compatible with regression suites.
webhook_enabled: true
steps:
  - key: classify
    name: Classify Issue
    type: script.run
    agent_id: default-agent
    timeout_seconds: 180
    params:
      script:
        interpreter: python
        path: scripts/classify.py
      workspace:
        connector_id: repo
        repository: team/sample
        ref: "0000000000000000000000000000000000000000"
        mode: read
  - key: respond
    name: Draft Triage Summary
    type: script.run
    agent_id: default-agent
    depends_on:
      - classify
    timeout_seconds: 180
    params:
      script:
        interpreter: python
        path: scripts/respond.py
      workspace:
        connector_id: repo
        repository: team/sample
        ref: "0000000000000000000000000000000000000000"
        mode: read
"""

_PR_REVIEW_WORKFLOW_TEMPLATE = """# Before running `agents-platform sync`:
# - Replace `agent_id: default-agent` with an authorized agent ID in your org/department.
id: pr-review
name: Pull Request Review
description: Multi-stage automated code quality and security review workflow.
webhook_enabled: true
steps:
  - key: diff_scan
    name: Scan Changed Files
    agent_id: default-agent
    prompt_template: >
      Review the pull request diff for scope, missing tests, and breaking
      interface changes.
    timeout_seconds: 240
  - key: security_review
    name: Security Review
    agent_id: default-agent
    depends_on:
      - diff_scan
    prompt_template: >
      Check changed paths for auth, tenant-scoping, secret-handling, and
      injection risks.
    timeout_seconds: 240
  - key: summary
    name: Review Summary
    agent_id: default-agent
    depends_on:
      - security_review
    prompt_template: >
      Synthesize findings from diff_scan and security_review into an
      actionable review checklist.
    timeout_seconds: 180
"""

_REGRESSION_SUITE_TEMPLATE = """{
  "name": "Smoke Regression Suite",
  "workflow_id": "triage",
  "workflow_revision": 1,
  "max_parallelism": 2,
  "cases": [
    {
      "key": "classify",
      "adapter": "json",
      "assertions": [
        "severity_present",
        "component_tagged"
      ],
      "tags": [
        "critical",
        "smoke"
      ],
      "depends_on": [],
      "timeout_seconds": 180,
      "max_retries": 0
    },
    {
      "key": "respond",
      "adapter": "json",
      "assertions": [
        "summary_nonempty"
      ],
      "tags": [
        "smoke"
      ],
      "depends_on": [
        "classify"
      ],
      "timeout_seconds": 180,
      "max_retries": 0
    }
  ],
  "gate": {
    "minimum_pass_rate": 1.0,
    "required_tags": [
      "critical"
    ],
    "maximum_flakes": 0,
    "maximum_security_failures": 0,
    "maximum_unresolved_attempts": 0,
    "require_confirmed_cleanup": true
  }
}
"""

_SCAFFOLD_FILES: tuple[tuple[str, str], ...] = (
    (".agents-platform/config.yaml", _CONFIG_TEMPLATE),
    (".agents-platform/workflows/triage.yaml", _TRIAGE_WORKFLOW_TEMPLATE),
    (".agents-platform/workflows/pr-review.yaml", _PR_REVIEW_WORKFLOW_TEMPLATE),
    (".agents-platform/regression/suite.json", _REGRESSION_SUITE_TEMPLATE),
)


def _safe_target_path(base_dir: Path, relative_path: str) -> Path:
    """Resolve `relative_path` strictly inside `base_dir` without symlink escapes."""
    rel = Path(relative_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"Unsafe scaffold path: {relative_path}")
    candidate = base_dir / rel
    current = base_dir
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Refusing to traverse symlink inside workspace: {current}")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(base_dir):
        raise ValueError(f"Path escapes target workspace: {relative_path}")
    return resolved


def init_workspace(target_dir: Path, *, force: bool = False) -> list[Path]:
    """Scaffold `.agents-platform/` templates inside `target_dir`.

    Enforces path containment and refuses to overwrite existing files unless
    `force=True`.
    """
    base_dir = Path(target_dir).resolve()
    if base_dir.exists() and not base_dir.is_dir():
        raise NotADirectoryError(f"Target path is not a directory: {base_dir}")
    base_dir.mkdir(parents=True, exist_ok=True)

    resolved_targets: list[tuple[Path, str]] = []
    for rel_path, content in _SCAFFOLD_FILES:
        dest = _safe_target_path(base_dir, rel_path)
        if dest.exists() and not force:
            raise FileExistsError(
                f"Refusing to overwrite existing file without --force: {dest}"
            )
        resolved_targets.append((dest, content))

    written: list[Path] = []
    for dest, content in resolved_targets:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        written.append(dest)
    return written

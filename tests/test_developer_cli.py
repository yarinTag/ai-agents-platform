"""Integration tests for Developer CLI (Phase O4): init, validate, sync, run."""
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest
import yaml

from backend.dependencies import get_config_manager, get_db_manager, get_workflow_engine
from backend.router_registry import register_routers
from backend.security.tokens import create_access_token
from cli.commands_init import init_workspace
from cli.commands_sync import (
    SyncConflictError,
    run_remote,
    sync_workspace,
    validate_workspace,
)
from cli.main import app as cli_app
from config import AgentConfig, ConfigManager
from persistence import DatabaseManager
from storage.regression_registry import install as install_regression
from workflows.engine import WorkflowEngine
from workflows.parser import WorkflowParser
from workflows.sandbox import SandboxManager


@pytest.fixture
def cli_lab(tmp_path, monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "isolated-cli-integration-key-000000000000")
    monkeypatch.setenv("PLATFORM_DEV_MODE", "1")
    monkeypatch.setenv("PLATFORM_REGRESSION_REGISTRY", "1")
    monkeypatch.setenv("PLATFORM_TENANT_STORAGE_ROOT", str(tmp_path / "tenant_files"))

    db = DatabaseManager(str(tmp_path / "cli_lab.db"))
    install_regression(db)
    db.create_organization(id="org1", name="Org One", slug="org-one")
    db.create_department(id="dept1", name="Engineering", organization_id="org1")
    db.create_user(
        id="user_admin",
        organization_id="org1",
        email="admin@org1.example.test",
        full_name="Org Admin",
        role="ORG_ADMIN",
        status="ACTIVE",
    )
    for agent_id, name in (("tester", "Tester Agent"), ("default-agent", "Default Agent")):
        db.save_agent(
            AgentConfig(
                id=agent_id,
                name=name,
                description=f"Seeded {agent_id} for CLI integration tests",
                system_prompt="Execute workflow steps.",
                organization_id="org1",
                department_id="dept1",
            )
        )
    db.save_mcp_connector({
        "id": "repo",
        "name": "Sample Repo Connector",
        "provider": "github",
        "status": "CONNECTED",
        "organization_id": "org1",
    })

    api = FastAPI()
    recorded_headers: list[tuple[str, str, dict[str, str]]] = []

    @api.middleware("http")
    async def _capture_headers(request: Request, call_next):
        recorded_headers.append((
            request.method,
            request.url.path,
            {k.lower(): v for k, v in request.headers.items()},
        ))
        return await call_next(request)

    api.dependency_overrides[get_db_manager] = lambda: db
    api.dependency_overrides[get_config_manager] = lambda: ConfigManager(str(tmp_path / "cfg"))
    engine = WorkflowEngine(
        db_manager=db,
        sandbox_manager=SandboxManager(base_sandboxes_dir=str(tmp_path / "sandboxes")),
    )
    api.dependency_overrides[get_workflow_engine] = lambda: engine
    register_routers(api)

    token = create_access_token({"sub": "user_admin", "org_id": "org1", "role": "ORG_ADMIN"})
    with TestClient(api) as client:
        yield db, client, token, recorded_headers


def test_init_creates_valid_scaffold_and_refuses_overwrite(tmp_path):
    workspace = tmp_path / "repo"
    created = init_workspace(workspace)
    assert len(created) == 4
    expected = {
        workspace / ".agents-platform" / "config.yaml",
        workspace / ".agents-platform" / "workflows" / "triage.yaml",
        workspace / ".agents-platform" / "workflows" / "pr-review.yaml",
        workspace / ".agents-platform" / "regression" / "suite.json",
    }
    assert {p.resolve() for p in created} == {p.resolve() for p in expected}

    cfg = yaml.safe_load((workspace / ".agents-platform" / "config.yaml").read_text(encoding="utf-8"))
    assert "server_url" in cfg and "department_id" in cfg
    assert not {"token", "api_key", "secret", "password"} & set(cfg.keys())

    # Scaffold workflows parse cleanly via the real WorkflowParser
    triage = WorkflowParser.from_yaml(
        (workspace / ".agents-platform" / "workflows" / "triage.yaml").read_text(encoding="utf-8")
    )
    assert [s.key for s in triage.steps] == ["classify", "respond"]

    with pytest.raises(FileExistsError):
        init_workspace(workspace, force=False)

    overwritten = init_workspace(workspace, force=True)
    assert len(overwritten) == 4


def test_validate_passes_on_scaffold_and_fails_on_invalid_yaml_json(tmp_path):
    workspace = tmp_path / "repo"
    init_workspace(workspace)
    ok_report = validate_workspace(workspace)
    assert ok_report.ok is True
    assert ok_report.workflows_checked == 2
    assert ok_report.regression_checked == 1
    assert ok_report.errors == []

    # 1. Invalid workflow YAML (cyclic dependency)
    bad_wf = workspace / ".agents-platform" / "workflows" / "bad.yaml"
    bad_wf.write_text(
        "name: Cyclic\nsteps:\n"
        "  - key: a\n    prompt_template: x\n    depends_on: [b]\n"
        "  - key: b\n    prompt_template: y\n    depends_on: [a]\n",
        encoding="utf-8",
    )
    report = validate_workspace(workspace)
    assert report.ok is False
    assert any(err.kind == "workflow" for err in report.errors)
    bad_wf.unlink()

    # 2. Invalid regression JSON (extra unknown field violates strict Contract)
    suite_path = workspace / ".agents-platform" / "regression" / "suite.json"
    bad_suite = json.loads(suite_path.read_text(encoding="utf-8"))
    bad_suite["unexpected_field"] = True
    suite_path.write_text(json.dumps(bad_suite), encoding="utf-8")
    report = validate_workspace(workspace)
    assert report.ok is False
    assert any(err.kind == "regression" for err in report.errors)

    # 3. Embedded secret in config.yaml must be rejected
    cfg_path = workspace / ".agents-platform" / "config.yaml"
    cfg_path.write_text("server_url: http://127.0.0.1:8000\ntoken: leaked-secret\n", encoding="utf-8")
    report = validate_workspace(workspace)
    assert report.ok is False
    assert any(err.kind == "config" for err in report.errors)


def test_sync_pushes_workflows_and_suites_with_auth_and_cas(cli_lab, tmp_path):
    db, client, token, recorded_headers = cli_lab
    workspace = tmp_path / "sync_repo"
    init_workspace(workspace)

    # Fail-closed before any HTTP request if local validation fails
    broken_wf = workspace / ".agents-platform" / "workflows" / "broken.yaml"
    broken_wf.write_text("not: [valid: yaml", encoding="utf-8")
    before_calls = len(recorded_headers)
    with pytest.raises(ValueError, match="Local validation failed"):
        sync_workspace(
            workspace,
            server_url="https://testserver",
            token=token,
            department_id="dept1",
            client=client,
        )
    assert len(recorded_headers) == before_calls
    broken_wf.unlink()

    # Keep only a script.run workflow so the regression suite can bind to it
    wf_dir = workspace / ".agents-platform" / "workflows"
    (wf_dir / "pr-review.yaml").unlink()
    (wf_dir / "triage.yaml").write_text(
        """id: script-check
name: Script Check Workflow
description: Deterministic regression workflow
steps:
  - key: check
    name: Run Check Script
    type: script.run
    agent_id: tester
    timeout_seconds: 120
    params:
      script:
        interpreter: python
        path: check.py
      workspace:
        connector_id: repo
        repository: team/sample
        ref: """ + ("a" * 40) + "\n",
        encoding="utf-8",
    )
    # Remove suite first so workflow syncs and gets its server-assigned ID + rev 1
    suite_path = workspace / ".agents-platform" / "regression" / "suite.json"
    suite_path.unlink()

    dry = sync_workspace(
        workspace,
        server_url="https://testserver",
        token=token,
        department_id="dept1",
        dry_run=True,
        client=client,
    )
    assert dry.dry_run is True and dry.workflows[0].action == "create"
    assert db.list_workflows(organization_id="org1") == []

    first_sync = sync_workspace(
        workspace,
        server_url="https://testserver",
        token=token,
        department_id="dept1",
        client=client,
    )
    assert first_sync.ok is True
    assert len(first_sync.workflows) == 1
    wf_id = first_sync.workflows[0].remote_id
    assert wf_id and first_sync.workflows[0].revision == 1

    # Now add a regression suite bound to the synced workflow and sync both (CAS update on workflow!)
    suite_payload = {
        "name": "CLI Regression Suite",
        "workflow_id": wf_id,
        "workflow_revision": 1,
        "cases": [
            {
                "key": "check",
                "adapter": "json",
                "assertions": ["ok"],
                "timeout_seconds": 120,
            }
        ],
    }
    suite_path.write_text(json.dumps(suite_payload), encoding="utf-8")

    # Simulate external edit on workflow so CAS revision advances to 2 -> expect 409 if stale,
    # or first verify normal CAS bump when workflow is at rev 1 -> rev 2.
    # Update suite's workflow_revision to 2? Wait: workflow is still at rev 1 before sync!
    # Sync suite first while workflow is at rev 1, then update workflow to rev 2.
    (wf_dir / "triage.yaml").unlink()
    suite_sync_1 = sync_workspace(
        workspace,
        server_url="https://testserver",
        token=token,
        department_id="dept1",
        client=client,
    )
    assert suite_sync_1.regression_suites[0].action == "create"
    assert suite_sync_1.regression_suites[0].revision == 1
    suite_id = suite_sync_1.regression_suites[0].remote_id
    assert suite_id is not None

    # Revise suite via CAS (expected_revision=1 -> revision=2)
    suite_payload["max_parallelism"] = 2
    suite_path.write_text(json.dumps(suite_payload), encoding="utf-8")
    suite_sync_2 = sync_workspace(
        workspace,
        server_url="https://testserver",
        token=token,
        department_id="dept1",
        client=client,
    )
    assert suite_sync_2.regression_suites[0].action == "revise"
    assert suite_sync_2.regression_suites[0].expected_revision == 1
    assert suite_sync_2.regression_suites[0].revision == 2

    # Verify workflow CAS update (rev 1 -> rev 2)
    suite_path.unlink()
    (wf_dir / "triage.yaml").write_text(
        """id: script-check
name: Script Check Workflow
description: Updated description
steps:
  - key: check
    name: Run Check Script
    type: script.run
    agent_id: tester
    timeout_seconds: 120
    params:
      script:
        interpreter: python
        path: check.py
      workspace:
        connector_id: repo
        repository: team/sample
        ref: """ + ("a" * 40) + "\n",
        encoding="utf-8",
    )
    wf_sync_2 = sync_workspace(
        workspace,
        server_url="https://testserver",
        token=token,
        department_id="dept1",
        client=client,
    )
    assert wf_sync_2.workflows[0].action == "update"
    assert wf_sync_2.workflows[0].expected_revision == 1
    assert wf_sync_2.workflows[0].revision == 2

    # Verify unauthorized token fails cleanly without leaking token
    bad_token = "forged-secret-token-value"
    with pytest.raises(RuntimeError) as exc_info:
        sync_workspace(
            workspace,
            server_url="https://testserver",
            token=bad_token,
            department_id="dept1",
            client=client,
        )
    assert bad_token not in str(exc_info.value)

    # Verify direct CAS conflict detection
    resp_conflict = client.put(
        f"/api/v1/workflows/{wf_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"expected_revision": 1, "description": "stale"},
    )
    assert resp_conflict.status_code == 409
    assert any(h.get("authorization") == f"Bearer {token}" for _, _, h in recorded_headers)


def test_run_sends_idempotency_key_for_workflow_and_regression(cli_lab, tmp_path):
    db, client, token, recorded_headers = cli_lab
    workspace = tmp_path / "run_repo"
    init_workspace(workspace)

    # Create a simple workflow via API and run it via run_remote
    wf_resp = client.post(
        "/api/v1/workflows",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "name": "CLI Run Target",
            "department_id": "dept1",
            "definition_yaml": (workspace / ".agents-platform" / "workflows" / "triage.yaml").read_text(encoding="utf-8"),
        },
    )
    assert wf_resp.status_code == 201
    wf_id = wf_resp.json()["id"]

    wf_exec = run_remote(
        "https://testserver",
        token,
        kind="workflow",
        target_id=wf_id,
        department_id="dept1",
        idempotency_key="wf-idem-001",
        use_queue=False,
        background=True,
        client=client,
    )
    assert wf_exec["workflow_id"] == wf_id
    exec_headers = [
        h for method, path, h in recorded_headers
        if method == "POST" and path == f"/api/v1/workflows/{wf_id}/execute"
    ]
    assert exec_headers and exec_headers[-1]["idempotency-key"] == "wf-idem-001"

    # Regression run with Idempotency-Key + idempotent replay
    script_wf = db.create_workflow(
        id="wf_reg_target",
        name="Reg Target",
        department_id="dept1",
        organization_id="org1",
        is_active=True,
        definition_json=json.dumps({
            "steps": [{
                "key": "check",
                "type": "script.run",
                "agent_id": "tester",
                "timeout_seconds": 120,
                "params": {
                    "script": {"interpreter": "python", "path": "check.py"},
                    "workspace": {"connector_id": "repo", "repository": "team/sample", "ref": "a" * 40},
                },
            }]
        }),
    )
    env_resp = client.post(
        "/api/v1/regression/environments",
        headers={"Authorization": f"Bearer {token}"},
        params={"department_id": "dept1"},
        json={"name": "Offline", "profile": "standard", "image_digest": "sha256:" + "b" * 64},
    )
    assert env_resp.status_code == 201
    env_id = env_resp.json()["object_id"]

    suite_resp = client.post(
        "/api/v1/regression/suites",
        headers={"Authorization": f"Bearer {token}"},
        params={"department_id": "dept1"},
        json={
            "name": "Run Suite",
            "workflow_id": script_wf.id,
            "workflow_revision": 1,
            "cases": [{"key": "check", "adapter": "json", "assertions": ["ok"], "timeout_seconds": 120}],
        },
    )
    assert suite_resp.status_code == 201
    suite_id = suite_resp.json()["object_id"]

    run_payload = {
        "suite_revision": 1,
        "environment_id": env_id,
        "environment_revision": 1,
        "target_commit": "a" * 40,
    }
    run_1 = run_remote(
        "https://testserver",
        token,
        kind="regression",
        target_id=suite_id,
        department_id="dept1",
        idempotency_key="reg-idem-001",
        payload=run_payload,
        client=client,
    )
    run_2 = run_remote(
        "https://testserver",
        token,
        kind="regression",
        target_id=suite_id,
        department_id="dept1",
        idempotency_key="reg-idem-001",
        payload=run_payload,
        client=client,
    )
    assert run_1["run_id"] == run_2["run_id"]
    with pytest.raises(SyncConflictError):
        run_remote(
            "https://testserver",
            token,
            kind="regression",
            target_id=suite_id,
            department_id="dept1",
            idempotency_key="reg-idem-001",
            payload={**run_payload, "target_commit": "b" * 40},
            client=client,
        )


def test_cli_entrypoint_init_validate_and_redacts_token(tmp_path, monkeypatch, capsys):
    workspace = tmp_path / "cli_app_repo"
    assert cli_app(["init", str(workspace)]) == 0
    assert cli_app(["validate", str(workspace)]) == 0

    secret_token = "super-secret-bearer-token-999"
    monkeypatch.setenv("AGENTS_PLATFORM_TOKEN", secret_token)
    monkeypatch.setenv("AGENTS_PLATFORM_URL", "http://127.0.0.1:9")
    # Trigger a validation failure before sync or connection failure without leaking token
    rc = cli_app(["sync", str(workspace), "--server-url", "not-a-valid-url"])
    assert rc == 1
    captured = capsys.readouterr()
    assert secret_token not in captured.out
    assert secret_token not in captured.err

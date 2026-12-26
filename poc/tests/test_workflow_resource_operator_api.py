"""Operator resource-lock diagnostics and authorized reconciliation API contracts."""
import hashlib
import json
from datetime import datetime

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from poc.tests.test_access_policy import access_lab, headers
from runtime.models import AgentRun, TaskStatus
from storage.workflow_resource_locks import (
    acquire_running,
    begin_resource_dispatch,
    enqueue_webhook,
    mark_terminal_cleanup,
)
from storage.workflow_resource_recovery import record_task_cleanup
from workflows.cancellation import admit_step


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _sign_v2(proposal, private_key):
    evidence_sha256 = hashlib.sha256(b'verified-host-cleanup-evidence').hexdigest()
    signed = {'statement': proposal, 'evidence_sha256': evidence_sha256}
    return {
        'statement': proposal,
        'evidence_sha256': evidence_sha256,
        'signature': private_key.sign(_canonical(signed)).hex(),
    }


def test_resource_locks_listing_and_clean_terminal_retirement(access_lab):
    db, client, actors = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    with db._get_connection() as conn:
        conn.execute(
            "UPDATE workflows SET is_active=1, webhook_enabled=1, webhook_token='tok_lock_diag' WHERE id=?",
            (workflow.id,),
        )
        conn.commit()
    workflow = db.get_workflow(workflow.id)

    db.create_workflow_execution('exec-clean', workflow.id, 'MANUAL',
                                 department_id=workflow.department_id, status='RUNNING')
    assert acquire_running(db, workflow, 'exec-clean', 'repo:billing')
    assert begin_resource_dispatch(db, workflow, 'exec-clean', 'repo:billing')

    now = datetime.now()
    task = AgentRun('task-clean', 'atlas_engineering_agent', None, 'input', TaskStatus.COMPLETED,
                    now, started_at=now, ended_at=now, organization_id='atlas')
    assert admit_step(db, task, dict(
        id='step-clean', execution_id='exec-clean', step_key='s1', agent_id=task.agent_id,
        status='COMPLETED', task_run_id=task.run_id, input_data='input', output_data='ok',
        input_tokens=0, output_tokens=0, cost_usd=0.0,
        started_at=now.isoformat(), completed_at=now.isoformat(),
    ))
    enqueue_webhook(db, workflow, {'seq': 1}, 'hash1', 'repo:billing', 30)

    # Insert 25 RELEASED workspaces sorted before 1 ACTIVE workspace to verify SQL-side filtering.
    for i in range(25):
        ws_task = AgentRun(f'a_ws_{i:02d}', 'atlas_engineering_agent', None, 'ws', TaskStatus.COMPLETED,
                           now, started_at=now, ended_at=now, organization_id='atlas')
        db.save_task_run(ws_task)
    active_ws_task = AgentRun('z_ws_active', 'atlas_engineering_agent', None, 'ws', TaskStatus.COMPLETED,
                              now, started_at=now, ended_at=now, organization_id='atlas')
    db.save_task_run(active_ws_task)
    with db._get_connection() as conn:
        for i in range(25):
            conn.execute(
                "INSERT INTO workflow_repo_workspaces (task_id, execution_id, workspace_json) VALUES (?, 'exec-clean', ?)",
                (f'a_ws_{i:02d}', json.dumps({'state': 'RELEASED'})),
            )
        conn.execute(
            "INSERT INTO workflow_repo_workspaces (task_id, execution_id, workspace_json) VALUES ('z_ws_active', 'exec-clean', ?)",
            (json.dumps({'state': 'ACTIVE'}),),
        )
        conn.execute("UPDATE workflow_executions SET status='COMPLETED', completed_at=? WHERE id='exec-clean'",
                     (now.isoformat(),))
        mark_terminal_cleanup(conn, 'exec-clean')
        conn.commit()

    # Cross-org isolation: Boreal admin sees nothing.
    boreal_headers = headers(actors['boreal', 'ORG_ADMIN'])
    assert client.get('/api/v1/workflows/resource-locks', headers=boreal_headers).json() == {'locks': [], 'truncated': False}
    assert client.get('/api/v1/workflows/executions/exec-clean/resource-lock',
                      headers=boreal_headers).status_code == 404

    # ORG_ADMIN with X-Department-ID narrowed to finance sees nothing from engineering.
    admin_finance = headers(actors['atlas', 'ORG_ADMIN'], department='atlas_finance')
    assert client.get('/api/v1/workflows/resource-locks', headers=admin_finance).json() == {'locks': [], 'truncated': False}

    # Atlas manager sees the lock, queued webhook, unreleased workspace (past 25 released rows), and unconfirmed task.
    manager_headers = headers(actors['atlas', 'MANAGER'])
    locks = client.get('/api/v1/workflows/resource-locks', headers=manager_headers).json()['locks']
    assert len(locks) == 1
    entry = locks[0]
    assert entry['execution_id'] == 'exec-clean'
    assert entry['resource_key'] == 'repo:billing'
    assert entry['ownership_state'] == 'terminal_awaiting_cleanup'
    assert entry['queued_webhook_count'] == 1
    assert 'unconfirmed_task_cleanup' in entry['missing_evidence']
    assert 'unreleased_repo_workspace' in entry['missing_evidence']
    assert entry['blockers']['unreleased_workspaces'] == [{'task_id': 'z_ws_active', 'state': 'ACTIVE'}]
    assert entry['can_retire_clean_terminal'] is False

    # Operator lacks manage permission (403/404); manager blocked (409) until cleanup receipts are recorded.
    assert client.post('/api/v1/workflows/executions/exec-clean/resource-lock/retire-clean',
                       headers=headers(actors['atlas', 'OPERATOR'])).status_code in (403, 404)
    assert client.post('/api/v1/workflows/executions/exec-clean/resource-lock/retire-clean',
                       headers=manager_headers).status_code == 409

    # Release the remaining workspace and confirm task cleanup -> ownership_state becomes terminal_ready_to_retire.
    with db._get_connection() as conn:
        conn.execute(
            "UPDATE workflow_repo_workspaces SET workspace_json=? WHERE task_id='z_ws_active'",
            (json.dumps({'state': 'RELEASED'}),),
        )
        conn.commit()
    record_task_cleanup(db, task)
    detail = client.get('/api/v1/workflows/executions/exec-clean/resource-lock',
                        headers=manager_headers).json()
    assert detail['ownership_state'] == 'terminal_ready_to_retire'
    assert detail['can_retire_clean_terminal'] is True
    assert detail['blockers']['unconfirmed_tasks'] == []
    assert detail['blockers']['unreleased_workspaces'] == []

    retired = client.post('/api/v1/workflows/executions/exec-clean/resource-lock/retire-clean',
                          headers=manager_headers)
    assert retired.status_code == 200
    assert retired.json() == {'retired': True, 'execution_id': 'exec-clean'}
    assert client.get('/api/v1/workflows/resource-locks', headers=manager_headers).json() == {'locks': [], 'truncated': False}
    with db._get_connection() as conn:
        audit = conn.execute(
            "SELECT actor FROM audit_logs WHERE entity_id='exec-clean' AND action='workflow.resource_lock.retired'"
        ).fetchall()
    assert [row['actor'] for row in audit] == [actors['atlas', 'MANAGER'].id]


def test_interruption_proposal_and_signed_reconciliation_api(access_lab, tmp_path, monkeypatch):
    db, client, actors = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    db.create_workflow_execution('exec-stuck', workflow.id, 'MANUAL',
                                 department_id=workflow.department_id, status='RUNNING')
    assert acquire_running(db, workflow, 'exec-stuck', 'repo:payments')
    assert begin_resource_dispatch(db, workflow, 'exec-stuck', 'repo:payments')
    now = datetime.now()
    task = AgentRun('task-stuck', 'atlas_engineering_agent', None, 'work', TaskStatus.RUNNING,
                    now, started_at=now, organization_id='atlas')
    assert admit_step(db, task, dict(
        id='step-stuck', execution_id='exec-stuck', step_key='s1', agent_id=task.agent_id,
        status='RUNNING', task_run_id=task.run_id, input_data='work', output_data=None,
        input_tokens=0, output_tokens=0, cost_usd=0.0,
        started_at=now.isoformat(), completed_at=None,
    ))
    with db._get_connection() as conn:
        conn.execute(
            """INSERT INTO hosted_model_requests
               (id, organization_id, department_id, execution_id, task_id, model,
                reserved_micros, state, pricing_json, created_at)
               VALUES ('req-unk', 'atlas', ?, 'exec-stuck', 'task-stuck', 'claude',
                       1250000, 'UNKNOWN', '{}', ?)""",
            (workflow.department_id, now.isoformat()),
        )
        conn.commit()

    manager_headers = headers(actors['atlas', 'MANAGER'])
    operator_headers = headers(actors['atlas', 'OPERATOR'])
    detail = client.get('/api/v1/workflows/executions/exec-stuck/resource-lock',
                        headers=manager_headers).json()
    assert detail['ownership_state'] == 'active_interruption_candidate'
    assert detail['can_prepare_recovery'] is True
    assert 'independent_interruption_receipt_required' in detail['missing_evidence']
    assert 'unknown_billing_reservation_preserved' in detail['missing_evidence']

    # Operator lacks manage permission for proposal.
    assert client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/recovery-proposal',
        json={'installation': 'prod-eu-1'},
        headers=operator_headers,
    ).status_code in (403, 404)

    # Configure host monitor config pinning installation='prod-eu-1' + public key.
    key = Ed25519PrivateKey.generate()
    wrong_key = Ed25519PrivateKey.generate()
    pub_path = tmp_path / 'monitor.pub'
    pub_path.write_bytes(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
    cfg_path = tmp_path / 'monitor.json'
    cfg_path.write_text(json.dumps({'installation': 'prod-eu-1', 'public_key_file': str(pub_path)}), encoding='utf-8')
    monkeypatch.delenv('PLATFORM_WORKFLOW_INTERRUPTION_PUBLIC_KEY_FILE', raising=False)
    monkeypatch.setenv('PLATFORM_WORKFLOW_INTERRUPTION_MONITOR_CONFIG', str(cfg_path))

    # Mismatched installation fails closed (409).
    assert client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/recovery-proposal',
        json={'installation': 'other-cluster'},
        headers=manager_headers,
    ).status_code == 409

    prop_resp = client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/recovery-proposal',
        json={'installation': 'prod-eu-1'},
        headers=manager_headers,
    )
    assert prop_resp.status_code == 200
    body = prop_resp.json()
    proposal = json.loads(body['proposal_json'])
    assert proposal['nonce'] == body['challenge_nonce']
    receipt = _sign_v2(proposal, key)

    # Reject supplying both proposal and proposal_json (400).
    assert client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/reconcile',
        json={'proposal': proposal, 'proposal_json': body['proposal_json'], 'receipt': receipt},
        headers=manager_headers,
    ).status_code == 400

    # Wrong signature is rejected (409).
    forged = _sign_v2(proposal, wrong_key)
    assert client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/reconcile',
        json={'proposal_json': body['proposal_json'], 'receipt': forged},
        headers=manager_headers,
    ).status_code == 409

    # Valid host-trusted receipt via proposal_json settles stuck owner, attributes operator, preserves UNKNOWN billing.
    ok = client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/reconcile',
        json={'proposal_json': body['proposal_json'], 'receipt': receipt},
        headers=manager_headers,
    )
    assert ok.status_code == 200
    assert ok.json() == {'reconciled': True, 'execution_id': 'exec-stuck', 'status': 'FAILED'}
    # Replaying the same signed receipt after settlement fails closed (409).
    assert client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/reconcile',
        json={'proposal_json': body['proposal_json'], 'receipt': receipt},
        headers=manager_headers,
    ).status_code == 409
    assert client.get('/api/v1/workflows/resource-locks', headers=manager_headers).json() == {'locks': [], 'truncated': False}
    with db._get_connection() as conn:
        charge = conn.execute("SELECT state, reserved_micros FROM hosted_model_requests WHERE id='req-unk'").fetchone()
        op_audit = conn.execute(
            "SELECT actor, details FROM audit_logs WHERE entity_id='exec-stuck' AND action='workflow.interruption.reconciled'"
        ).fetchall()
    assert charge['state'] == 'UNKNOWN' and charge['reserved_micros'] == 1250000
    assert [row['actor'] for row in op_audit] == [actors['atlas', 'MANAGER'].id]
    assert json.loads(op_audit[0]['details'])['organization_id'] == 'atlas'

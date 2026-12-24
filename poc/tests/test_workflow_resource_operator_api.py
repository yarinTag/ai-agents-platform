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

    # Mark execution terminal + outer cleanup confirmed, but task cleanup receipt is still missing.
    with db._get_connection() as conn:
        conn.execute("UPDATE workflow_executions SET status='COMPLETED', completed_at=? WHERE id='exec-clean'",
                     (now.isoformat(),))
        mark_terminal_cleanup(conn, 'exec-clean')
        conn.commit()

    # Cross-org isolation: Boreal admin sees nothing.
    boreal_headers = headers(actors['boreal', 'ORG_ADMIN'])
    assert client.get('/api/v1/workflows/resource-locks', headers=boreal_headers).json() == {'locks': []}
    assert client.get('/api/v1/workflows/executions/exec-clean/resource-lock',
                      headers=boreal_headers).status_code == 404

    # Atlas manager sees the lock, queued webhook, and missing task cleanup receipt.
    manager_headers = headers(actors['atlas', 'MANAGER'])
    locks = client.get('/api/v1/workflows/resource-locks', headers=manager_headers).json()['locks']
    assert len(locks) == 1
    entry = locks[0]
    assert entry['execution_id'] == 'exec-clean'
    assert entry['resource_key'] == 'repo:billing'
    assert entry['ownership_state'] == 'terminal_awaiting_cleanup'
    assert entry['queued_webhook_count'] == 1
    assert 'unconfirmed_task_cleanup' in entry['missing_evidence']
    assert entry['can_retire_clean_terminal'] is False

    # Operator lacks manage permission (403/404); manager blocked (409) until cleanup receipt is recorded.
    assert client.post('/api/v1/workflows/executions/exec-clean/resource-lock/retire-clean',
                       headers=headers(actors['atlas', 'OPERATOR'])).status_code in (403, 404)
    assert client.post('/api/v1/workflows/executions/exec-clean/resource-lock/retire-clean',
                       headers=manager_headers).status_code == 409

    # Record task cleanup confirmation; now diagnostic flips to can_retire_clean_terminal=True.
    record_task_cleanup(db, task)
    detail = client.get('/api/v1/workflows/executions/exec-clean/resource-lock',
                        headers=manager_headers).json()
    assert detail['can_retire_clean_terminal'] is True
    assert detail['blockers']['unconfirmed_tasks'] == []

    retired = client.post('/api/v1/workflows/executions/exec-clean/resource-lock/retire-clean',
                          headers=manager_headers)
    assert retired.status_code == 200
    assert retired.json() == {'retired': True, 'execution_id': 'exec-clean'}
    assert client.get('/api/v1/workflows/resource-locks', headers=manager_headers).json() == {'locks': []}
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
    # Add an UNKNOWN billing reservation that must be surfaced and preserved after retirement.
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
    detail = client.get('/api/v1/workflows/executions/exec-stuck/resource-lock',
                        headers=manager_headers).json()
    assert detail['ownership_state'] == 'active_interruption_candidate'
    assert detail['can_prepare_recovery'] is True
    assert 'independent_interruption_receipt_required' in detail['missing_evidence']
    assert 'unknown_billing_reservation_preserved' in detail['missing_evidence']
    assert len(detail['blockers']['unknown_billing_reservations']) == 1

    # Generate nonce-bound proposal.
    prop_resp = client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/recovery-proposal',
        json={'installation': 'prod-eu-1'},
        headers=manager_headers,
    )
    assert prop_resp.status_code == 200
    body = prop_resp.json()
    assert body['protocol'] == 'workflow-interruption-v2'
    assert body['execution_id'] == 'exec-stuck'
    assert body['installation'] == 'prod-eu-1'
    proposal = json.loads(body['proposal_json'])
    assert proposal['nonce'] == body['challenge_nonce']

    key = Ed25519PrivateKey.generate()
    wrong_key = Ed25519PrivateKey.generate()
    receipt = _sign_v2(proposal, key)

    # Fail closed if no host-configured public key is present.
    monkeypatch.delenv('PLATFORM_WORKFLOW_INTERRUPTION_PUBLIC_KEY_FILE', raising=False)
    monkeypatch.delenv('PLATFORM_WORKFLOW_INTERRUPTION_MONITOR_CONFIG', raising=False)
    assert client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/reconcile',
        json={'proposal': proposal, 'receipt': receipt},
        headers=manager_headers,
    ).status_code == 409

    # Configure trusted host public key.
    pub_path = tmp_path / 'monitor.pub'
    pub_path.write_bytes(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
    monkeypatch.setenv('PLATFORM_WORKFLOW_INTERRUPTION_PUBLIC_KEY_FILE', str(pub_path))

    # Wrong signature is rejected (409).
    forged = _sign_v2(proposal, wrong_key)
    assert client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/reconcile',
        json={'proposal': proposal, 'receipt': forged},
        headers=manager_headers,
    ).status_code == 409

    # Valid host-trusted receipt settles the stuck owner and preserves UNKNOWN billing reservation.
    ok = client.post(
        '/api/v1/workflows/executions/exec-stuck/resource-lock/reconcile',
        json={'proposal': proposal, 'receipt': receipt},
        headers=manager_headers,
    )
    assert ok.status_code == 200
    assert ok.json() == {'reconciled': True, 'execution_id': 'exec-stuck', 'status': 'FAILED'}
    assert client.get('/api/v1/workflows/resource-locks', headers=manager_headers).json() == {'locks': []}
    with db._get_connection() as conn:
        charge = conn.execute("SELECT state, reserved_micros FROM hosted_model_requests WHERE id='req-unk'").fetchone()
    assert charge['state'] == 'UNKNOWN' and charge['reserved_micros'] == 1250000

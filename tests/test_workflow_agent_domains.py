"""Real SQLite workflow admissions and authenticated execution evidence."""
import hashlib
import json
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.dependencies import get_db_manager
from backend.router_registry import register_routers
from backend.security import create_access_token
from runtime.models import AgentRun, TaskStatus
from storage import agent_domains as domains
from test_workflow_chat import setup
from workflows.cancellation import admit_step
from workflows.parser import WorkflowParser, validate_workflow_definition
from workflows.step_runner import WorkflowStepRunner


@pytest.fixture
def bound(setup):
    db, identity, _ = setup
    with db._get_connection() as conn:
        domain = domains.create_domain(conn, org_id='org-chat', dept_id='dept-chat',
                                       agent_id='chat-agent', name='Notes', actor_id='chat-user')
    raw = {'name': 'Inspect', 'steps': [{'key': 'inspect', 'agent_id': 'chat-agent',
           'prompt_template': 'Inspect.', 'params': {'agent_domain_id': domain['domain_id']}}]}
    validate_workflow_definition(raw)
    db.create_workflow(id='wf-domain', name='Inspect', definition_json=json.dumps(raw),
                       organization_id='org-chat', department_id='dept-chat')
    db.create_workflow_execution(execution_id='exec-domain', workflow_id='wf-domain',
                                 trigger_type='MANUAL', department_id='dept-chat')
    return db, identity, domain['domain_id'], WorkflowParser.from_dict(raw).steps[0]


def admit(db, domain, suffix='1'):
    task = AgentRun(run_id='wf_task_domain_' + suffix, agent_id='chat-agent', project_id=None,
                    prompt='Inspect.', status=TaskStatus.RUNNING, created_at=datetime.now(),
                    organization_id='org-chat')
    record = dict(id='step-domain-' + suffix, execution_id='exec-domain', step_key='inspect',
                  agent_id=task.agent_id, status='RUNNING', task_run_id=task.run_id, input_data=task.prompt,
                  output_data=None, input_tokens=0, output_tokens=0, cost_usd=0,
                  started_at=datetime.now().isoformat(), completed_at=None)
    assert admit_step(db, task, record, domain_id=domain)
    return task, record


def complete(db, task, record):
    task.status, task.result = TaskStatus.COMPLETED, 'private text'
    db.save_task_run(task)
    record.update(status='COMPLETED', output_data='filtered output', completed_at=datetime.now().isoformat())
    domains.settle_workflow_writer(db, record, observed_result=task.result)


def test_real_application_inventory_previews_domain_history(bound):
    from storage.workflow_history_snapshot import extract_workflow_history
    db, _, domain, _ = bound
    task, record = admit(db, domain)
    complete(db, task, record)
    with db._get_connection() as conn:
        source = conn.execute('PRAGMA database_list').fetchone()[2]
    snapshot = extract_workflow_history(source, 'org-chat')
    assert snapshot.report()['agent_domain_archive']['counts']['workflow_domain_attempts'] == 1


def test_archive_requires_settled_exact_step_output(bound):
    from storage.domain_history_archive import capture
    from storage.configuration_snapshot import MigrationConflict
    db, _, domain, _ = bound
    task, record = admit(db, domain)
    with db._get_connection() as conn, pytest.raises(MigrationConflict, match='writer'):
        capture(conn, 'org-chat')
    complete(db, task, record)
    with db._get_connection() as conn:
        assert capture(conn, 'org-chat')['workflow_domain_attempts'][0]['state'] == 'PROMOTED'
        conn.execute('SAVEPOINT remove_receipt')
        conn.execute('DELETE FROM workflow_domain_attempts')
        with pytest.raises(MigrationConflict, match='missing workflow promotion'):
            capture(conn, 'org-chat')
        conn.execute('ROLLBACK TO remove_receipt')
        conn.execute('RELEASE remove_receipt')
        conn.execute("UPDATE workflow_step_runs SET output_data='changed' WHERE id=?", (record['id'],))
        with pytest.raises(MigrationConflict, match='promotion differs'):
            capture(conn, 'org-chat')


def test_domain_admission_receipt_and_log(bound):
    db, identity, domain, _ = bound
    task, record = admit(db, domain)
    with pytest.raises(ValueError, match='Another active'):
        admit(db, domain, '2')
    assert db.get_task_run('wf_task_domain_2') is None
    complete(db, task, record)
    with pytest.raises(ValueError, match='no longer current'):
        domains.settle_workflow_writer(db, record, observed_result=task.result)
    with db._get_connection() as conn:
        versions = domains.list_versions(conn, org_id='org-chat', dept_id='dept-chat', domain_id=domain)
        assert len(versions) == 1
        assert versions[0]['manifest'] == [{'artifact_id': record['id'], 'kind': 'workflow_step_output',
                                            'sha256': hashlib.sha256(b'filtered output').hexdigest()}]
    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db
    with TestClient(app, headers={'Authorization': 'Bearer ' + create_access_token(identity)}) as client:
        result = client.get('/api/v1/workflows/executions/exec-domain')
        assert result.status_code == 200, result.text
        evidence = result.json()['step_runs'][0]['agent_domain']
        assert evidence['state'] == 'PROMOTED' and evidence['promoted_version'] == 1
        assert evidence['base_version'] == 0 and evidence['domain_id'] == domain
        assert client.post('/api/v1/agent-environments/domains?department_id=dept-chat',
                           json={'agent_id': 'missing', 'name': 'Wrong'}).status_code == 404


@pytest.mark.parametrize('action', ['freeze', 'expire', 'replace', 'cancel'])
def test_stale_domain_attempt_cannot_promote(bound, action):
    db, _, domain, _ = bound
    task, record = admit(db, domain)
    with db._get_connection() as conn:
        if action == 'freeze':
            domains.set_domain_frozen(conn, org_id='org-chat', dept_id='dept-chat', domain_id=domain, frozen=True)
        elif action == 'cancel':
            conn.execute("UPDATE workflow_executions SET status='CANCELLING' WHERE id='exec-domain'")
        else:
            conn.execute("UPDATE agent_domains SET lease_expires_at='2000-01-01' WHERE domain_id=?", (domain,))
    if action == 'replace':
        admit(db, domain, '2')
    complete(db, task, record)
    assert record['status'] == 'FAILED'
    with db._get_connection() as conn:
        current = domains.get_domain(conn, org_id='org-chat', dept_id='dept-chat', domain_id=domain)
        assert current['head_version'] == 0
        assert current['active_writer_attempt_id'] == ('wf_task_domain_2' if action == 'replace' else None)


def test_failed_runtime_releases_writer_without_promotion(bound):
    db, _, domain, step = bound
    result = WorkflowStepRunner(db, None).execute(step, 'exec-domain', {}, {}, 'dept-chat')
    assert result.status == 'FAILED' and 'Runtime capability' in result.error
    with db._get_connection() as conn:
        current = domains.get_domain(conn, org_id='org-chat', dept_id='dept-chat', domain_id=domain)
        assert current['head_version'] == 0 and current['active_writer_attempt_id'] is None
    admit(db, domain, '2')


def test_domain_preflight_rejects_playground_wrong_agent_and_quarantine(bound):
    from workflows.backend_policy import preflight_backends
    db, _, domain, _ = bound
    workflow = db.get_workflow('wf-domain')
    definition = WorkflowParser.from_dict(json.loads(workflow.definition_json))
    with pytest.raises(ValueError, match='Playground'):
        preflight_backends(definition, db=db, workflow=workflow, playground=True)
    definition.steps[0].agent_id = 'other'
    with pytest.raises(ValueError, match='unavailable'):
        preflight_backends(definition, db=db, workflow=workflow)
    definition.steps[0].agent_id = 'chat-agent'
    complete(db, *admit(db, domain))
    with db._get_connection() as conn:
        domains.quarantine_version(conn, org_id='org-chat', dept_id='dept-chat', domain_id=domain,
                                   version=1, reason='Review', actor_id='chat-user')
    with pytest.raises(ValueError, match='unavailable'):
        preflight_backends(definition, db=db, workflow=workflow)
    with pytest.raises(ValueError, match='quarantined'):
        admit(db, domain, '2')

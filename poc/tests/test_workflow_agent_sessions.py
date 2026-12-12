"""Signed Slack replies and durable session reservations without model execution."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import pytest

from integrations.tool_scopes import prepare_execution_context
from governance.models import PolicyDocument
from governance.store import save as save_policy
from backend.workflow_session_worker import consume
from poc.tests.test_channel_ingress_api import BASE, configure, slack_headers
from poc.tests.test_generic_governance_api import auth, baseline
from runtime.models import AgentRun, TaskStatus
from runtime.env_hygiene import strip_secrets
from storage.channel_bindings import create
from storage.workflow_agent_sessions import (SessionConflict, authorize_start, authorize_worker,
    claim_input, mark_pause_clean, open_wait, record_turn, settle_input)
from workflows.agent_session_config import session_configuration
from workflows.backend_policy import preflight_backends
from workflows.parser import WorkflowParser
from workflows.engine import WorkflowEngine
from workflows.sandbox import SandboxManager

SLACK_SUBJECT = 'U12345678'
ACTOR = 'atlas_ORG_ADMIN'
THREAD = '1730000000.123'


def _link_slack(baseline):
    db, client = baseline
    connector = configure(client, db, 'slack')
    binding = create(db, 'atlas', 'atlas_engineering', ACTOR, connector, 'slack', 'C12345678',
                     {'send_notifications': False, 'trigger_workflows': True, 'approve_decisions': False})
    challenge = client.post(f'/api/v1/governance/external-identities/connectors/{connector}/challenges',
                            headers=auth()).json()
    proof = urlencode({'team_id': 'T12345678', 'api_app_id': 'A12345678', 'command': '/platform-link',
                       'user_id': SLACK_SUBJECT, 'text': challenge['code']}).encode()
    path = f'{BASE}/{connector}'
    assert client.post(path, content=proof, headers={**slack_headers(proof),
        'Content-Type': 'application/x-www-form-urlencoded'}).status_code == 200
    assert client.post(f"/api/v1/governance/external-identities/challenges/{challenge['id']}/confirm",
                       headers=auth(), json={'subject': SLACK_SUBJECT}).status_code == 201

    return path, {'binding_id': binding['id'], 'thread_ts': THREAD}


def _open(baseline, *, with_checkpoint=False, backend='direct_api', before_open=None):
    db, client = baseline
    path, session = _link_slack(baseline)
    identifier, task = _prepare_run(db, session, with_checkpoint,
                                    backend=backend, before_open=before_open)
    return db, client, path, identifier, task


def _prepare_run(db, session, with_checkpoint, *, now=None, before_open=None, backend='direct_api'):
    raw = {'steps': [{'key': 'follow-up', 'type': 'agent.session', 'agent_id': 'atlas_engineering',
                     'params': {'session': session, 'execution_backend': backend}}]}
    if with_checkpoint:
        raw['steps'].append({'key': 'after', 'depends_on': ['follow-up'], 'condition': 'false'})
    definition = WorkflowParser.from_yaml(WorkflowParser.from_dict(raw).to_yaml())
    step = definition.steps[0]
    assert step.type == 'agent.session'
    with pytest.raises(ValueError, match='enabled interactive Direct API'):
        preflight_backends(definition)
    workflow = db.create_workflow(id='interactive', name='Interactive', definition_json=json.dumps(raw),
                                  organization_id='atlas', department_id='atlas_engineering')
    execution = db.create_workflow_execution('interactive-run', workflow.id, 'MANUAL', department_id=workflow.department_id)
    prepare_execution_context(db, execution, workflow, definition, {'sub': ACTOR})
    session_id = ('sdk_54b0d2d8-2cdc-45f6-9888-8951545c93c2' if backend == 'claude_code' else 'api_' + 'a' * 32)
    task = AgentRun('wf_task_interactive', step.agent_id, None, 'First turn', TaskStatus.COMPLETED,
                    datetime.now(), organization_id='atlas', session_id=session_id)
    db.save_task_run(task)
    db.save_workflow_step_run(dict(id='interactive-step', execution_id=execution.id, step_key=step.key,
        agent_id=step.agent_id, status='RUNNING', task_run_id=task.run_id, input_data=None, output_data=None,
        input_tokens=0, output_tokens=0, cost_usd=0, started_at=None, completed_at=None, error_message=None))
    checkpoint = None
    if with_checkpoint:
        authorize_start(db, task.run_id, 'atlas', execution.id, None, None)
        if before_open:
            before_open(execution, task)
        record_turn(db, task.run_id, 0)
        checkpoint = {'outputs': {}, 'trigger_payload': {}, 'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0.0}
    identifier = open_wait(db, workflow, execution.id, step.key, task.run_id, task.session_id, ACTOR,
                           session_configuration(step), checkpoint=checkpoint, now=now)
    return identifier, task


def _reply(number, text, *, thread=THREAD, user=SLACK_SUBJECT):
    return json.dumps({'type': 'event_callback', 'event_id': f'EvSession{number}', 'team_id': 'T12345678',
                       'api_app_id': 'A12345678', 'event': {'type': 'message', 'channel': 'C12345678',
                           'ts': f'1730000001.{number:03d}', 'thread_ts': thread, 'user': user, 'text': text}}).encode()


def test_agent_session_signed_reply_routes_to_one_session_and_finishes_input(baseline):
    db, client, path, identifier, task = _open(baseline)
    assert db.get_workflow_execution('interactive-run').status == 'WAITING_INPUT'
    rejected = _reply(1, 'unlinked', user='U87654321')
    assert client.post(path, content=rejected, headers=slack_headers(rejected)).status_code == 202
    assert claim_input(db, identifier) is None
    raw = _reply(2, 'Check these details.')
    assert client.post(path, content=raw + b' ', headers=slack_headers(raw)).status_code == 403
    assert client.post(path, content=raw, headers=slack_headers(raw)).status_code == 202
    assert client.post(path, content=raw, headers=slack_headers(raw)).status_code == 200
    claim = claim_input(db, identifier)
    assert (claim['session_id'], claim['task_id'], claim['text']) == (task.session_id, task.run_id, 'Check these details.')
    assert claim_input(db, identifier) is None
    assert not settle_input(db, identifier, claim['sequence'], claim['claim_token'])
    db.save_task_run(task)  # Supply persisted completion evidence without invoking inference.
    assert not settle_input(db, identifier, claim['sequence'], 'wrong-claim-token')
    assert settle_input(db, identifier, claim['sequence'], claim['claim_token'])
    done = _reply(3, '/done')
    assert client.post(path, content=done, headers=slack_headers(done)).status_code == 202
    claim = claim_input(db, identifier)
    assert (claim['kind'], claim['text']) == ('DONE', None)
    assert settle_input(db, identifier, claim['sequence'], claim['claim_token'], finished=True)
    with db._get_connection() as connection:
        assert connection.execute('SELECT state FROM workflow_agent_sessions WHERE id=?', (identifier,)).fetchone()[0] == 'CLOSED'
        assert connection.execute('SELECT count(*) FROM workflow_agent_session_inputs WHERE text IS NOT NULL').fetchone()[0] == 0
        assert connection.execute('SELECT count(*) FROM channel_ingress_outbox WHERE status!=?', ('COMPLETED',)).fetchone()[0] == 0


def test_agent_session_pending_message_cannot_outlive_binding_revision(baseline):
    db, client, path, identifier, _ = _open(baseline)
    reply = _reply(5, 'Queued note')
    assert client.post(path, content=reply, headers=slack_headers(reply)).status_code == 202
    with db._get_connection() as connection:
        connection.execute('UPDATE channel_bindings SET revision=revision+1 WHERE organization_id=?', ('atlas',))
        connection.commit()
    assert claim_input(db, identifier) is None
    with db._get_connection() as connection:
        assert connection.execute('SELECT state FROM workflow_agent_sessions WHERE id=?', (identifier,)).fetchone()[0] == 'REVOKED'
        assert tuple(connection.execute('SELECT state,text FROM workflow_agent_session_inputs').fetchone()) == ('REJECTED', None)


def test_agent_session_claimed_turn_and_done_restore_one_dag_checkpoint(baseline, monkeypatch, tmp_path):
    db, client, path, identifier, task = _open(baseline, with_checkpoint=True)
    monkeypatch.setenv('PLATFORM_WORKFLOW_AGENT_SESSIONS', '1')
    mark_pause_clean(db, 'interactive-run')
    sandbox = SandboxManager(str(tmp_path / 'sandboxes'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    reply = _reply(6, 'Provide a final answer.')
    assert client.post(path, content=reply, headers=slack_headers(reply)).status_code == 202
    claim = claim_input(db, identifier)
    with pytest.raises(SessionConflict, match='reserved input'):
        authorize_start(db, task.run_id, 'atlas', 'interactive-run', task.session_id, 'fabricated')
    authorize_start(db, task.run_id, 'atlas', 'interactive-run', task.session_id, claim['claim_token'])
    with pytest.raises(SessionConflict, match='already has a runtime owner'):
        authorize_start(db, task.run_id, 'atlas', 'interactive-run', task.session_id, claim['claim_token'])
    assert authorize_worker(db, task.run_id, 'interactive-run', task.session_id) == 1
    task.result = 'The final answer.'
    task.input_tokens = 17
    task.output_tokens = 11
    db.save_task_run(task)
    consume(engine)
    assert db.get_workflow_execution('interactive-run').status == 'WAITING_INPUT'
    record_turn(db, task.run_id, 1)
    consume(engine)
    done = _reply(7, '/done')
    assert client.post(path, content=done, headers=slack_headers(done)).status_code == 202
    consume(engine)
    assert db.get_workflow_execution('interactive-run').status == 'WAITING_INPUT'
    consume(engine)
    consume(engine)
    result = db.get_workflow_execution('interactive-run')
    assert (result.status, result.total_input_tokens, result.total_output_tokens) == ('COMPLETED', 17, 11)
    with db._get_connection() as connection:
        rows = {row['step_key']: tuple(row)[1:] for row in connection.execute(
            'SELECT step_key,status,output_data FROM workflow_step_runs WHERE execution_id=?', (result.id,))}
    assert rows == {'follow-up': ('COMPLETED', 'The final answer.'), 'after': ('SKIPPED', None)}


def test_agent_session_cancellation_requires_settled_turn_and_clears_inbox(baseline):
    db, client, path, identifier, task = _open(baseline, with_checkpoint=True)
    cancel = '/api/v1/workflows/executions/interactive-run/cancel'
    assert client.post(cancel, headers=auth()).status_code == 409
    mark_pause_clean(db, 'interactive-run')
    for number in (8, 9):
        reply = _reply(number, 'Queued follow-up.')
        assert client.post(path, content=reply, headers=slack_headers(reply)).status_code == 202
    claim = claim_input(db, identifier)
    authorize_start(db, task.run_id, 'atlas', 'interactive-run', task.session_id, claim['claim_token'])
    assert client.post(cancel, headers=auth()).status_code == 409
    record_turn(db, task.run_id, 1)
    response = client.post(cancel, headers=auth())
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'CANCELLED'
    assert claim_input(db, identifier) is None
    with db._get_connection() as connection:
        assert connection.execute('SELECT count(*) FROM workflow_agent_session_inputs WHERE text IS NOT NULL').fetchone()[0] == 0


def test_agent_session_revocation_after_done_prevents_dag_restore(baseline, monkeypatch):
    db, client, path, _, _ = _open(baseline, with_checkpoint=True)
    monkeypatch.setenv('PLATFORM_WORKFLOW_AGENT_SESSIONS', '1')
    mark_pause_clean(db, 'interactive-run')
    engine = WorkflowEngine(db)
    done = _reply(10, '/done')
    assert client.post(path, content=done, headers=slack_headers(done)).status_code == 202
    consume(engine)
    with db._get_connection() as connection:
        connection.execute("DELETE FROM external_identity_links WHERE organization_id='atlas'")
        connection.commit()
    consume(engine)
    assert db.get_workflow_execution('interactive-run').status == 'FAILED'
    with db._get_connection() as connection:
        assert connection.execute('SELECT resumed FROM workflow_agent_session_checkpoints').fetchone()[0] == 0


GITHUB_SECRET = 'local-signed-comment-fixture-' + 'x' * 32
GITHUB_CONNECTOR = 'atlas_github'
GITHUB_SECRET_ENV = 'PLATFORM_GITHUB_SESSION_SIGNING_SECRETS'
GITHUB_SOURCE = {'provider': 'github', 'connector_id': GITHUB_CONNECTOR, 'repository_id': 41, 'pull_number': 7}


def _github_comment(client, identifier, text, *, repository=41, pull=7, installation=17, sender=901,
                    private=True, action='created', includes_pr=True, seconds_ago=0, tampered=False,
                    inline=False, base_id=None):
    slug = 'owner/repository' if repository == 41 else 'owner/other'
    actor = {'id': sender, 'type': 'User', 'login': 'fixture-user'}
    issue = {'number': pull}
    if includes_pr:
        issue['pull_request'] = {'url': f'https://api.github.com/repos/{slug}/pulls/{pull}'}
    created = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
    payload = {'action': action, 'installation': {'id': installation}, 'sender': actor,
               'repository': {'id': repository, 'full_name': slug, 'private': private},
               'comment': {'id': identifier, 'user': actor, 'body': text,
                   'created_at': created.strftime('%Y-%m-%dT%H:%M:%SZ')}}
    if inline:
        url = issue['pull_request']['url']
        payload['pull_request'] = {'number': pull, 'url': url, 'base': {'repo': {'id': base_id or repository}}}
        payload['comment']['pull_request_url'] = url
    else:
        payload['issue'] = issue
    body = json.dumps(payload).encode()
    digest = hmac.new(GITHUB_SECRET.encode(), body, hashlib.sha256).hexdigest()
    headers = {'X-GitHub-Event': 'pull_request_review_comment' if inline else 'issue_comment',
               'X-Hub-Signature-256': 'sha256=' + digest}
    return client.post(f'{BASE}/{GITHUB_CONNECTOR}', content=body + (b' ' if tampered else b''), headers=headers)


def _link_github(baseline, monkeypatch):
    db, client = baseline
    monkeypatch.setenv(GITHUB_SECRET_ENV, json.dumps({'atlas': {GITHUB_CONNECTOR: GITHUB_SECRET}}))
    connector = db.get_mcp_connector(GITHUB_CONNECTOR)
    connector.configuration.update(allowed_repos=['owner/repository', 'owner/other'],
        github_installation_id=17, github_session_repositories={'41': 'owner/repository', '42': 'owner/other'},
        github_identity_repository_id=41, github_identity_pull_number=6)
    db.save_mcp_connector(connector)
    path = '/api/v1/governance/external-identities'
    challenge_result = client.post(f'{path}/connectors/{GITHUB_CONNECTOR}/challenges', headers=auth())
    assert challenge_result.status_code == 201, challenge_result.text
    challenge = challenge_result.json()
    assert challenge['proof_url'] == 'https://github.com/owner/repository/pull/6'
    code = '/platform-link ' + challenge['code']
    confirm = f"{path}/challenges/{challenge['id']}/confirm"
    assert _github_comment(client, 101, code, pull=7).status_code == 200
    assert _github_comment(client, 102, code, pull=6, private=False).status_code == 200
    assert _github_comment(client, 102, code, pull=6, inline=True).status_code == 200
    assert client.post(confirm, headers=auth(), json={'subject': '901'}).status_code == 409
    assert _github_comment(client, 103, code, pull=6).status_code == 200
    assert client.post(confirm, headers=auth(), json={'subject': '901'}).status_code == 201
    return db, client


def test_agent_session_github_comment_reaches_exact_session_and_done_restores_dag(baseline, monkeypatch, tmp_path):
    db, client = _link_github(baseline, monkeypatch)
    identifier, task = _prepare_run(db, GITHUB_SOURCE, True, now=int(datetime.now(timezone.utc).timestamp()) - 10)
    monkeypatch.setenv('PLATFORM_WORKFLOW_AGENT_SESSIONS', '1')
    mark_pause_clean(db, 'interactive-run')
    sandbox = SandboxManager(str(tmp_path / 'sandboxes'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    assert _github_comment(client, 104, 'tampered', tampered=True).status_code == 403
    assert _github_comment(client, 105, 'wrong installation', installation=18).status_code == 403
    assert _github_comment(client, 106, 'non-PR comment', includes_pr=False).status_code == 200
    assert _github_comment(client, 107, 'edited comment', action='edited').status_code == 200
    assert _github_comment(client, 108, 'old comment', seconds_ago=60).status_code == 202
    assert _github_comment(client, 109, 'wrong PR', pull=8).status_code == 202
    assert _github_comment(client, 110, 'wrong repo', repository=42).status_code == 202
    assert _github_comment(client, 111, 'different user', sender=902).status_code == 202
    assert claim_input(db, identifier) is None
    assert _github_comment(client, 112, 'Please finish the review.').status_code == 202
    assert _github_comment(client, 112, 'Please finish the review.').status_code == 200
    claim = claim_input(db, identifier)
    assert (claim['provider'], claim['session_id'], claim['text']) == (
        'github', task.session_id, 'Please finish the review.')
    authorize_start(db, task.run_id, 'atlas', 'interactive-run', task.session_id, claim['claim_token'])
    assert authorize_worker(db, task.run_id, 'interactive-run', task.session_id) == 1
    task.result = 'Review complete.'
    db.save_task_run(task)
    record_turn(db, task.run_id, 1)
    consume(engine)
    assert _github_comment(client, 112, '/done', inline=True, base_id=42).status_code == 400
    assert _github_comment(client, 112, '/done', inline=True).status_code == 202
    assert _github_comment(client, 112, '/done', inline=True).status_code == 200
    consume(engine)
    consume(engine)
    assert db.get_workflow_execution('interactive-run').status == 'COMPLETED'
    with db._get_connection() as connection:
        assert connection.execute("SELECT count(*) FROM channel_ingress_outbox WHERE status!='COMPLETED'").fetchone()[0] == 0
        assert connection.execute('SELECT count(*) FROM workflow_agent_session_inputs WHERE text IS NOT NULL').fetchone()[0] == 0


def test_agent_session_github_revoked_repository_grant_discards_queued_reply(baseline, monkeypatch):
    db, client = _link_github(baseline, monkeypatch)
    identifier, _ = _prepare_run(db, GITHUB_SOURCE, True, now=int(datetime.now(timezone.utc).timestamp()) - 10)
    assert _github_comment(client, 114, 'Queued comment').status_code == 202
    db.revoke_department_mcp_access('atlas_engineering', GITHUB_CONNECTOR)
    assert claim_input(db, identifier) is None
    with db._get_connection() as connection:
        row = connection.execute('SELECT state,text FROM workflow_agent_session_inputs').fetchone()
        assert tuple(row) == ('REJECTED', None)
    monkeypatch.setenv('PLATFORM_AGENT_ENV_PASSTHROUGH', GITHUB_SECRET_ENV)
    assert GITHUB_SECRET_ENV not in strip_secrets({GITHUB_SECRET_ENV: GITHUB_SECRET})


def test_agent_session_github_initial_turn_cannot_transfer_to_changed_connector(baseline, monkeypatch):
    db, _ = _link_github(baseline, monkeypatch)

    def change_repository_mapping(execution, task):
        assert authorize_worker(db, task.run_id, execution.id, None) == 0
        connector = db.get_mcp_connector(GITHUB_CONNECTOR)
        connector.configuration['github_session_repositories']['41'] = 'owner/other'
        db.save_mcp_connector(connector)
        with pytest.raises(SessionConflict, match='authority changed'):
            authorize_worker(db, task.run_id, execution.id, None)

    with pytest.raises(SessionConflict, match='no settled receipt for the current conversation'):
        _prepare_run(db, GITHUB_SOURCE, True, before_open=change_repository_mapping)


def test_agent_session_github_current_repository_policy_revocation_discards_queued_reply(baseline, monkeypatch):
    db, client = _link_github(baseline, monkeypatch)
    identifier, _ = _prepare_run(db, GITHUB_SOURCE, True, now=int(datetime.now(timezone.utc).timestamp()) - 10)
    assert _github_comment(client, 115, 'Queued before revocation').status_code == 202
    save_policy(db, 'atlas', 'department', 'atlas_engineering', PolicyDocument(default='deny'), 0, ACTOR)
    assert claim_input(db, identifier) is None
    with db._get_connection() as connection:
        assert tuple(connection.execute('SELECT state,text FROM workflow_agent_session_inputs').fetchone()) == ('REJECTED', None)


def test_agent_session_github_connector_cannot_be_replaced_or_moved_across_tenants(baseline, monkeypatch):
    db, client = _link_github(baseline, monkeypatch)
    base = '/api/v1/mcp/connectors'
    failed = client.post(base, headers=auth(org='boreal'),
                         json={'id': GITHUB_CONNECTOR, 'name': 'Foreign', 'provider': 'github'})
    assert failed.status_code == 404, failed.text
    failed = client.put(f'{base}/{GITHUB_CONNECTOR}', headers=auth(), json={'organization_id': 'boreal'})
    assert failed.status_code == 403, failed.text
    assert db.get_mcp_connector(GITHUB_CONNECTOR).organization_id == 'atlas'

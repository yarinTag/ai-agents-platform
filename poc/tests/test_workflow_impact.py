"""Workflow impact on real guarded FastAPI and SQLite, with signed GitHub deliveries."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import time

import pytest

from poc.tests.test_generic_governance_api import auth, baseline
from integrations.github_impact import project_impact
from storage.external_identities import connector_settings
from storage.workflow_impact import record_observations

REPOSITORY = 'owner/repository'
CONNECTOR = 'atlas_github'
SECRET = 'isolated-workflow-impact-webhook-signing-key'
BRANCH = 'agent/impact/run-publish'
COMMIT = 'a' * 40
METRICS = '/api/v1/workflows/metrics/impact'
RECEIVER = '/api/v1/channel-ingress/' + CONNECTOR


def stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def configure(db, env):
    connector = db.get_mcp_connector(CONNECTOR)
    connector.configuration.update(github_installation_id=17, github_session_repositories={'41': REPOSITORY},
                                   github_identity_repository_id=41, github_identity_pull_number=1)
    db.save_mcp_connector(connector)
    env.setenv('PLATFORM_GITHUB_SESSION_SIGNING_SECRETS', json.dumps({'atlas': {CONNECTOR: SECRET}}))


def confirmed_publication(db, now, number=17, *, shared=False):
    dept = 'atlas_engineering'
    db.create_workflow(id='impact', name='Impact', department_id=dept,
                       organization_id='atlas', definition_json='{"steps":[]}')
    db.create_workflow_execution(execution_id='impact-run', workflow_id='impact', department_id=dept,
                                 trigger_type='MANUAL')
    with db._get_connection() as conn:
        conn.execute("""INSERT INTO task_runs(run_id,agent_id,organization_id,prompt,status,created_at)
            VALUES ('impact-task',?,'atlas','test','completed',?)""", (dept, stamp(now - 200)))
        conn.execute("""INSERT INTO workflow_step_runs(id,execution_id,step_key,agent_id,status,task_run_id)
            VALUES ('impact-step','impact-run','publish',?,'COMPLETED','impact-task')""", (dept,))
        if shared:
            from storage.shared_workspace import install_shared_workspace_schema
            install_shared_workspace_schema(conn)
            conn.execute("UPDATE workflow_executions SET created_at=? WHERE id='impact-run'", (stamp(now - 200),))
            conn.execute("""INSERT INTO shared_run_workspaces(execution_id,organization_id,department_id,workflow_id,
                workflow_revision,connector_id,repository,host_id,local_root,editor_step,editor_agent_id,state)
                VALUES ('impact-run','atlas',?,'impact',1,?,?,'test-host','fixture','edit',?,'RELEASED')""",
                (dept, CONNECTOR, REPOSITORY, dept))
            conn.execute("""INSERT INTO shared_workspace_publications(execution_id,organization_id,generation,
                frozen_digest,base_commit,base_branch,connector_id,repository,step_key,publisher_agent_id,publisher_task_id,
                branch,commit_oid,tree_oid,changed_files,state,pull_request_number,pull_request_url,updated_at)
                VALUES ('impact-run','atlas',1,'digest','base','main',?,?,'publish',?,'impact-task',
                ?,?,'tree',1,'PR_CONFIRMED',?,?,?)""",
                (CONNECTOR, REPOSITORY, dept, BRANCH, COMMIT, number, f'https://github.com/{REPOSITORY}/pull/{number}',
                 stamp(now - 170)))
    if shared:
        return
    db.save_mcp_tool({'id': 'impact-open', 'connector_id': CONNECTOR, 'name': 'open_pull_request',
                      'description': 'Persisted publication tool'})
    db.save_mcp_tool_call({'id': 'call_repo_impact', 'connector_id': CONNECTOR, 'tool_id': 'impact-open',
        'agent_id': dept, 'task_id': 'impact-task', 'run_id': 'impact-task', 'status': 'COMPLETED',
        'started_at': stamp(now - 190), 'completed_at': stamp(now - 170),
        'arguments': {'repository': REPOSITORY, 'branch': BRANCH, 'commit': COMMIT, 'base': 'main'},
        'result': json.dumps({'changed': True, 'branch': BRANCH, 'commit': COMMIT,
            'pull_request_number': number, 'pull_request_url': f'https://github.com/{REPOSITORY}/pull/{number}'})})


def payload(now, *, action='closed', number=17, sha=COMMIT):
    return {'action': action, 'number': number, 'installation': {'id': 17},
        'repository': {'id': 41, 'full_name': REPOSITORY},
        'pull_request': {'id': 300 + number, 'number': number,
            'url': f'https://api.github.com/repos/{REPOSITORY}/pulls/{number}',
            'head': {'ref': BRANCH, 'sha': sha}, 'base': {'repo': {'id': 41}},
            'state': 'closed' if action == 'closed' else 'open', 'merged': action == 'closed',
            'created_at': stamp(now - 180), 'updated_at': stamp(now - 180),
            'merged_at': stamp(now - 60), 'merge_commit_sha': 'b' * 40}}


def deliver(client, data, event='pull_request', signing_secret=SECRET):
    raw = json.dumps(data).encode()
    signature = hmac.new(signing_secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(RECEIVER, content=raw, headers={'X-GitHub-Event': event,
        'X-Hub-Signature-256': 'sha256=' + signature, 'Content-Type': 'application/json'})


@pytest.mark.parametrize('shared', [False, True], ids=['publication-audit', 'shared-publication'])
def test_signed_merge_and_review_activity_are_deduplicated_and_tenant_scoped(baseline, monkeypatch, shared):
    db, client = baseline
    configure(db, monkeypatch)
    now = int(time.time())
    # Arrival before the application saves its publication acknowledgement is supported.
    assert deliver(client, payload(now), signing_secret='wrong').status_code == 403
    assert deliver(client, payload(now)).status_code == 200
    assert deliver(client, payload(now, action='opened')).status_code == 200
    confirmed_publication(db, now, shared=shared)
    review = payload(now, action='created')
    review.update(sender={'id': 3, 'type': 'User', 'login': 'reviewer'},
        comment={'id': 65, 'user': {'id': 3, 'type': 'User'}, 'body': 'private prose',
            'created_at': stamp(now - 120), 'pull_request_url': review['pull_request']['url']})
    for _ in range(2):
        assert deliver(client, review, 'pull_request_review_comment').status_code in (200, 202)
        assert deliver(client, payload(now)).status_code == 200
    assert deliver(client, payload(now, number=30)).status_code == 200
    response = client.get(METRICS, headers=auth('MEMBER'))
    assert response.status_code == 200, response.text
    assert response.json()['workflows'] == [{
        'workflow_id': 'impact', 'name': 'Impact', 'pull_requests': 1, 'merged': 1,
        'open': 0, 'closed': 0, 'unobserved': 0, 'review_comments_observed': 1, 'reverted': 0,
        'pull_requests_with_observations': 1, 'average_time_to_merge_seconds': 120.0,
    }]
    assert client.get(METRICS, headers=auth(org='boreal')).json()['workflows'] == []
    assert 'private prose' not in response.text


def test_unanchored_provider_pr_remains_unobserved(baseline, monkeypatch):
    db, client = baseline
    configure(db, monkeypatch)
    now = int(time.time())
    confirmed_publication(db, now)
    assert deliver(client, payload(now, sha='c' * 40)).status_code == 200
    row, = client.get(METRICS, headers=auth()).json()['workflows']
    assert row['unobserved'] == 1 and row['merged'] == 0
    assert row['average_time_to_merge_seconds'] is None


def test_revert_receipt_counts_once_and_preserves_historical_merge(baseline, monkeypatch):
    db, client = baseline
    configure(db, monkeypatch)
    now = int(time.time())
    confirmed_publication(db, now)
    data = json.dumps(payload(now)).encode()
    with db._get_connection() as conn:
        _, _, settings, version = connector_settings(conn, CONNECTOR)
    signature = 'sha256=' + hmac.new(SECRET.encode(), data, hashlib.sha256).hexdigest()
    observation = project_impact(data, {'x-github-event': 'pull_request', 'x-hub-signature-256': signature}, settings, now)
    record_observations(db, CONNECTOR, version, [observation], revert=('another-branch', '1' * 40, '2' * 40))
    row, = client.get(METRICS, headers=auth()).json()['workflows']
    assert row['merged'] == 1 and row['reverted'] == 0
    for _ in range(2):
        record_observations(db, CONNECTOR, version, [observation], revert=('main', '3' * 40, '4' * 40))
    row, = client.get(METRICS, headers=auth()).json()['workflows']
    assert row['merged'] == 1 and row['reverted'] == 1


def test_reconciliation_requires_operator_and_frozen_publication_authority(baseline, monkeypatch):
    db, client = baseline
    configure(db, monkeypatch)
    confirmed_publication(db, int(time.time()))
    path = '/api/v1/workflows/executions/impact-run/impact/reconcile'
    body = {'evidence_id': 'call_repo_impact'}
    assert client.post(path, json=body, headers=auth('MEMBER')).status_code == 404
    assert client.post(path, json=body, headers=auth(org='boreal')).status_code == 404
    assert client.post(path, json=body, headers=auth()).status_code == 404
    combined = {**body, 'revert_candidate_sha': 'c' * 40, 'discover_revert': True}
    assert client.post(path, json=combined, headers=auth()).status_code == 422

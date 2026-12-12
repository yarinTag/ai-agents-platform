"""Workflow impact on real guarded FastAPI and SQLite, with signed GitHub deliveries."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import time

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from integrations import github_prs, repo_workspace
from integrations.github_impact import project_impact
from integrations.tool_scopes import prepare_execution_context
from poc.tests.test_generic_governance_api import auth, baseline
from poc.tests.test_github_revert_evidence import LocalGitObjects
from poc.tests.test_repo_cache import git
from storage.external_identities import connector_settings
from storage.workflow_impact import record_observations
from workflows.parser import WorkflowParser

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


def payload(now, *, action='closed', number=17, sha=COMMIT, branch=BRANCH, merge_sha='b' * 40):
    return {'action': action, 'number': number, 'installation': {'id': 17},
        'repository': {'id': 41, 'full_name': REPOSITORY},
        'pull_request': {'id': 300 + number, 'number': number,
            'url': f'https://api.github.com/repos/{REPOSITORY}/pulls/{number}',
            'head': {'ref': branch, 'sha': sha}, 'base': {'repo': {'id': 41}},
            'state': 'closed' if action == 'closed' else 'open', 'merged': action == 'closed',
            'created_at': stamp(now - 180), 'updated_at': stamp(now - 180),
            'merged_at': stamp(now - 60), 'merge_commit_sha': merge_sha}}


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


def test_workflow_publication_and_real_git_history_update_impact(baseline, monkeypatch, tmp_path):
    db, client = baseline
    configure(db, monkeypatch)
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', 'example.invalid/impact@sha256:' + 'a' * 64)
    department = 'atlas_engineering'
    db.grant_department_mcp_access(department, CONNECTOR, ['clone_repository', 'open_pull_request', 'get_pull_request'],
                                  organization_id='atlas')
    definition = {'steps': [{'key': 'publish', 'agent_id': department, 'prompt_template': 'Publish the report.',
        'params': {'workspace': {'connector_id': CONNECTOR, 'repository': REPOSITORY, 'mode': 'write'}}}]}
    workflow = db.create_workflow(id='impact', name='Impact', department_id=department,
                                  organization_id='atlas', definition_json=json.dumps(definition))
    execution = db.create_workflow_execution(execution_id='impact-run', workflow_id=workflow.id,
                                             department_id=department, trigger_type='MANUAL')
    parsed = WorkflowParser.from_dict(definition)
    prepare_execution_context(db, execution, workflow, parsed, {'sub': 'atlas_ORG_ADMIN'})
    db.update_workflow_execution(execution.id, status='RUNNING')
    now = int(time.time())
    with db._get_connection() as conn:
        conn.execute("""INSERT INTO task_runs(run_id,agent_id,organization_id,prompt,status,created_at)
            VALUES ('impact-task',?,'atlas','Publish the report.','completed',?)""", (department, stamp(now)))
        conn.execute("""INSERT INTO workflow_step_runs(id,execution_id,step_key,agent_id,status,task_run_id)
            VALUES ('impact-step',?,'publish',?,'COMPLETED','impact-task')""", (execution.id, department))

    remote = tmp_path / 'remote'
    worktree, gitdir = tmp_path / 'worktree', tmp_path / 'gitdir'
    git(tmp_path, 'init', '--template=', '--initial-branch=main', str(remote))
    git(remote, 'config', 'user.name', 'Impact fixture')
    git(remote, 'config', 'user.email', 'fixture@example.test')
    (remote / 'report.txt').write_text('Initial report\n', encoding='utf-8')
    git(remote, 'add', 'report.txt')
    git(remote, 'commit', '--no-gpg-sign', '-m', 'Initial report')
    base = git(remote, 'rev-parse', 'HEAD')
    git(tmp_path, '-c', 'protocol.file.allow=always', 'clone', f'--separate-git-dir={gitdir}',
        remote.as_uri(), str(worktree))
    (worktree / 'report.txt').write_text('Updated report\n', encoding='utf-8')
    workspace = {'worktree': str(worktree), 'gitdir': str(gitdir), 'connector_id': CONNECTOR,
                 'repository': REPOSITORY, 'execution_id': execution.id, 'task_id': 'impact-task',
                 'base_branch': 'main', 'commit': base}

    run_git = repo_workspace._run

    def local_git(args, env, timeout=180, *, stdin=None):
        return run_git([args[0], '-c', 'protocol.file.allow=always', '-c', 'protocol.https.allow=never',
                        '-c', f'url.{remote.as_uri()}.insteadOf=https://github.com/{REPOSITORY}.git',
                        *args[1:]], env, timeout, stdin=stdin)

    provider = FastAPI()
    pull = {}

    @provider.post('/repos/owner/repository/pulls', status_code=201)
    async def open_pull(request: Request):
        assert request.headers['Authorization'] == 'Bearer atlas-private-fixture-secret'
        draft = await request.json()
        assert draft['draft'] is True and draft['base'] == 'main'
        assert git(remote, 'rev-parse', 'main') == base
        pull.update(branch=draft['head'], head=git(remote, 'rev-parse', f"refs/heads/{draft['head']}"))
        return {'number': 17, 'html_url': f'https://github.com/{REPOSITORY}/pull/17'}

    with TestClient(provider) as github:
        def open_draft(host, path, headers, *, payload, accepted):
            assert host == 'api.github.com'
            response = github.post(path, headers=headers, json=payload)
            assert response.status_code in accepted, response.text
            return response.json()

        monkeypatch.setattr(repo_workspace, '_run', local_git)
        monkeypatch.setattr(repo_workspace, 'request_json', open_draft)
        receipt = repo_workspace.publish_workspace(db, parsed.steps[0], workspace, 'Fixture update.')

    assert receipt['draft'] is True and receipt['commit'] == pull['head'] and receipt['branch'] == pull['branch']
    db.update_workflow_execution(execution.id, status='COMPLETED')
    before, = client.get(METRICS, headers=auth()).json()['workflows']
    assert (before['pull_requests'], before['merged'], before['unobserved']) == (1, 0, 1)

    git(remote, 'merge', '--no-ff', pull['branch'], '-m', 'Merge fixture pull request')
    merge_sha = git(remote, 'rev-parse', 'HEAD')
    assert git(remote, 'rev-list', '--parents', '-n', '1', merge_sha).split() == [merge_sha, base, pull['head']]
    assert (remote / 'report.txt').read_text(encoding='utf-8') == 'Updated report\n'
    completed = payload(now, sha=pull['head'], branch=pull['branch'], merge_sha=merge_sha)
    merged_at = int(git(remote, 'show', '-s', '--format=%ct', merge_sha))
    completed['pull_request'].update(created_at=stamp(now), updated_at=stamp(merged_at), merged_at=stamp(merged_at))
    for _ in range(2):
        assert deliver(client, completed).status_code == 200
    after, = client.get(METRICS, headers=auth()).json()['workflows']
    assert (after['pull_requests'], after['merged'], after['unobserved']) == (1, 1, 0)
    assert after['average_time_to_merge_seconds'] == merged_at - now

    git(remote, 'revert', '--no-edit', '-m', '1', merge_sha)
    revert_sha = git(remote, 'rev-parse', 'HEAD')
    assert (remote / 'report.txt').read_text(encoding='utf-8') == 'Initial report\n'
    facts = completed['pull_request']
    facts['base'] = {'ref': 'main', 'repo': {'id': 41, 'full_name': REPOSITORY}}
    objects = LocalGitObjects(remote)

    @provider.get('/repos/owner/repository/{suffix:path}')
    def provider_read(suffix: str, request: Request):
        assert request.headers['Authorization'] == 'Bearer atlas-private-fixture-secret'
        if suffix == 'pulls/17':
            return facts
        if suffix == 'pulls/17/comments':
            assert request.query_params['page'] == '1'
            return []
        return objects.get(suffix)

    with TestClient(provider) as github:
        def read_evidence(host, path, headers, params):
            assert host == 'api.github.com'
            response = github.get(path, headers=headers, params=params)
            assert response.status_code == 200, response.text
            return response.json()

        monkeypatch.setattr(github_prs, 'request_json', read_evidence)
        evidence, = db.list_mcp_tool_calls(task_id='impact-task')
        for _ in range(2):
            scan = client.post(f'/api/v1/workflows/executions/{execution.id}/impact/reconcile', headers=auth(),
                               json={'evidence_id': evidence.id, 'revert_candidate_sha': revert_sha})
            assert scan.status_code == 200, scan.text
            assert scan.json()['revert_verified'] is True

    reverted, = client.get(METRICS, headers=auth()).json()['workflows']
    assert (reverted['merged'], reverted['reverted'], reverted['average_time_to_merge_seconds']) == (1, 1, merged_at - now)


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

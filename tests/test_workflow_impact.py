"""Workflow impact on real guarded FastAPI and SQLite, with signed GitHub deliveries."""
from datetime import datetime, timezone
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import time

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.dependencies import get_config_manager
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from integrations import github_prs, repo_workspace
from integrations.github_impact import project_impact
from integrations.tool_scopes import prepare_execution_context
from tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_workflow_engine, listen_on_loopback,
)
from tests.test_generic_governance_api import auth, baseline
from tests.test_github_revert_evidence import LocalGitObjects
from tests.test_repo_cache import git
from storage.external_identities import connector_settings
from storage.runtime_settings import OrganizationRuntimeSettings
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


@pytest.mark.parametrize('execution_mode', ['publisher', 'workflow', 'lost-push', 'lost-draft'])
def test_workflow_publication_and_real_git_history_update_impact(baseline, monkeypatch, tmp_path, execution_mode):
    db, client = baseline
    configure(db, monkeypatch)
    image = os.environ.get('WORKFLOW_SCRIPT_TEST_IMAGE') if execution_mode == 'workflow' else None
    if execution_mode == 'workflow' and not image:
        pytest.skip('Requires the pinned disposable Docker host image.')
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', image or 'example.invalid/impact@sha256:' + 'a' * 64)
    monkeypatch.setattr(repo_workspace, '_ROOT', tmp_path / 'workspaces')
    monkeypatch.setenv('PLATFORM_REPO_CACHE_DIR', str(tmp_path / 'cache'))
    department = 'atlas_engineering'
    db.grant_department_mcp_access(department, CONNECTOR,
                                  ['clone_repository', 'open_pull_request', 'get_pull_request', 'get_pull_request_diff'],
                                  organization_id='atlas')
    definition = {'steps': [{'key': 'publish', 'agent_id': department, 'prompt_template': 'Publish the report.',
        'params': {'workspace': {'connector_id': CONNECTOR, 'repository': REPOSITORY, 'mode': 'write', 'ref': 'main'},
                   'required_outcome': 'pull_request'}}]}
    workflow = db.create_workflow(id='impact', name='Impact', department_id=department,
                                  organization_id='atlas', definition_json=json.dumps(definition))

    remote = tmp_path / 'remote'
    worktree, gitdir = tmp_path / 'worktree', tmp_path / 'gitdir'
    git(tmp_path, 'init', '--template=', '--initial-branch=main', str(remote))
    git(remote, 'config', 'user.name', 'Impact fixture')
    git(remote, 'config', 'user.email', 'fixture@example.test')
    (remote / 'report.txt').write_text('Initial report\n', encoding='utf-8')
    git(remote, 'add', 'report.txt')
    git(remote, 'commit', '--no-gpg-sign', '-m', 'Initial report')
    base = git(remote, 'rev-parse', 'HEAD')
    now = int(time.time())

    run_git = repo_workspace._run

    def local_git(args, env, timeout=180, *, stdin=None):
        result = run_git([args[0], '-c', 'protocol.file.allow=always', '-c', 'protocol.https.allow=never',
                        '-c', f'url.{remote.as_uri()}.insteadOf=https://github.com/{REPOSITORY}.git',
                        *args[1:]], env, timeout, stdin=stdin)
        if execution_mode == 'lost-push' and 'push' in args:
            raise TimeoutError()
        return result

    provider = FastAPI()
    pull = {}
    model_calls = []

    @provider.post('/v1/messages')
    async def messages(request: Request):
        assert request.headers['x-api-key'] == 'isolated-impact-fixture'
        body = await request.json()
        model_calls.append(body['messages'])
        assert body['stream'] is False
        result = {'id': 'fixture-model-response', 'role': 'assistant',
                  'usage': {'input_tokens': 12, 'output_tokens': 4}}
        if len(model_calls) == 1:
            assert body['messages'][-1]['content'] == 'Publish the report.'
            assert any(tool['name'] == 'Edit' for tool in body['tools'])
            return {**result, 'stop_reason': 'tool_use', 'content': [{
                'type': 'tool_use', 'id': 'tool_edit_report', 'name': 'Edit', 'input': {
                    'file_path': 'report.txt', 'old_string': 'Initial report', 'new_string': 'Updated report',
                },
            }]}
        assert len(model_calls) == 2
        assert body['messages'][-1]['content'][0]['content'] == 'File edited.'
        return {**result, 'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': 'Report updated.'}]}

    @provider.post('/repos/owner/repository/pulls', status_code=201)
    async def open_pull(request: Request):
        assert request.headers['Authorization'] == 'Bearer atlas-private-fixture-secret'
        draft = await request.json()
        assert draft['draft'] is True and draft['base'] == 'main'
        assert git(remote, 'rev-parse', 'main') == base
        pull.update(branch=draft['head'], head=git(remote, 'rev-parse', f"refs/heads/{draft['head']}"),
                    created_at=int(time.time()))
        pull['response'] = {'number': 17, 'html_url': f'https://github.com/{REPOSITORY}/pull/17',
            'draft': True, 'state': 'open', 'changed_files': 1, 'updated_at': stamp(pull['created_at']),
            'head': {'sha': pull['head'], 'ref': pull['branch'], 'repo': {'full_name': REPOSITORY}},
            'base': {'sha': base, 'ref': 'main', 'repo': {'full_name': REPOSITORY}}}
        return pull['response']

    @provider.get('/repos/owner/repository/git/ref/heads/{branch:path}')
    def branch_head(branch: str):
        return {'ref': 'refs/heads/' + branch, 'object': {'type': 'commit', 'sha': git(remote, 'rev-parse', branch)}}

    @provider.get('/repos/owner/repository/pulls')
    def list_drafts(head: str, base: str):
        assert head == 'owner:' + pull['branch'] and base == 'main'
        return [pull['response']]

    with TestClient(provider) as github:
        def open_draft(host, path, headers, *, payload, accepted):
            assert host == 'api.github.com'
            response = github.post(path, headers=headers, json=payload)
            assert response.status_code in accepted, response.text
            if execution_mode == 'lost-draft':
                raise TimeoutError()
            return response.json()

        monkeypatch.setattr(repo_workspace, '_run', local_git)
        monkeypatch.setattr(repo_workspace, 'request_json', open_draft)
        if execution_mode == 'workflow':
            monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(b'i' * 32).decode())
            monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'false')
            monkeypatch.setenv('DIRECT_ANTHROPIC_INPUT_USD_PER_MILLION', '2')
            monkeypatch.setenv('DIRECT_ANTHROPIC_OUTPUT_USD_PER_MILLION', '3')
            monkeypatch.setenv('NO_PROXY', '127.0.0.1')
            OrganizationRuntimeSettings(db, 'atlas').save({'runtime_provider': 'direct_anthropic'},
                {'direct_anthropic': 'isolated-impact-fixture'}, 'atlas_ORG_ADMIN')
            agent = db.get_agent(department)
            agent.runtime_provider = 'direct_anthropic'
            agent.model = 'claude-sonnet-4-6'
            agent.allowed_tools = ['Edit']
            db.save_agent(agent)
            with listen_on_loopback(provider) as endpoint:
                runtime = LoopbackDirectRuntime(endpoint + '/v1')
                bus = EventBus()
                config = client.app.dependency_overrides[get_config_manager]()
                configure_runtime(runtime, db, config, EventService(db, bus), bus)
                configure_workflow_engine(db, runtime, client.app)
                try:
                    response = client.post('/api/v1/workflows/impact/execute?use_queue=false', headers=auth(), json={})
                    assert response.status_code == 200, response.text
                    execution = db.get_workflow_execution(response.json()['id'])
                    detail = client.get(f'/api/v1/workflows/executions/{execution.id}', headers=auth()).json()
                    assert detail['status'] == 'COMPLETED', detail
                    step, = detail['step_runs']
                    assert step['status'] == 'COMPLETED' and 'Draft pull request' in step['output_data']
                    task_id = step['task_run_id']
                    workspace = repo_workspace.load_workspace(db, task_id)
                    assert workspace['state'] == 'RELEASED' and not Path(workspace['root']).exists()
                    assert [(event['name'], event['diff']['path']) for event in step['events']
                            if event['type'] == 'tool_finished'] == [('Edit', 'report.txt')]
                    assert len(model_calls) == 2
                finally:
                    runtime.shutdown()
        else:
            execution = db.create_workflow_execution(execution_id='impact-run', workflow_id=workflow.id,
                                                     department_id=department, trigger_type='MANUAL')
            parsed = WorkflowParser.from_dict(definition)
            prepare_execution_context(db, execution, workflow, parsed, {'sub': 'atlas_ORG_ADMIN'})
            db.update_workflow_execution(execution.id, status='RUNNING')
            task_id = 'impact-task'
            with db._get_connection() as conn:
                conn.execute("""INSERT INTO task_runs(run_id,agent_id,organization_id,prompt,status,created_at)
                    VALUES (?,?, 'atlas','Publish the report.','completed',?)""", (task_id, department, stamp(now)))
                conn.execute("""INSERT INTO workflow_step_runs(id,execution_id,step_key,agent_id,status,task_run_id)
                    VALUES ('impact-step',?,'publish',?,'RUNNING',?)""", (execution.id, department, task_id))
            git(tmp_path, '-c', 'protocol.file.allow=always', 'clone', f'--separate-git-dir={gitdir}',
                remote.as_uri(), str(worktree))
            (worktree / 'report.txt').write_text('Updated report\n', encoding='utf-8')
            workspace = {'worktree': str(worktree), 'gitdir': str(gitdir), 'connector_id': CONNECTOR,
                         'repository': REPOSITORY, 'execution_id': execution.id, 'task_id': task_id,
                         'base_branch': 'main', 'commit': base}
            if execution_mode.startswith('lost-'):
                with pytest.raises(repo_workspace.ToolAccessError):
                    repo_workspace.publish_workspace(db, parsed.steps[0], workspace, 'Fixture update.')
                db.update_workflow_execution(execution.id, status='FAILED')
                def observe(host, path, headers, params):
                    assert host == 'api.github.com'
                    return github.get(path, headers=headers, params=params).json()
                monkeypatch.setattr(github_prs, 'request_json', observe)
                url = f'/api/v1/workflows/executions/{execution.id}/steps/impact-step/publication/reconcile'
                assert client.post(url, headers=auth('MEMBER')).status_code in (403, 404)
                result = client.post(url, headers=auth())
                assert result.status_code == 200, result.text
                assert result.json()['state'] == execution_mode[5:].upper() + '_CONFIRMED'
                assert client.post(url, headers=auth()).status_code == 409
                assert bool(pull) == (execution_mode == 'lost-draft')
                return
            repo_workspace.publish_workspace(db, parsed.steps[0], workspace, 'Fixture update.')
            with db._get_connection() as conn:
                conn.execute("UPDATE workflow_step_runs SET status='COMPLETED' WHERE id='impact-step'")
            db.update_workflow_execution(execution.id, status='COMPLETED')

    evidence, = [call for call in db.list_mcp_tool_calls(task_id=task_id) if (call.arguments or {}).get('branch') == pull['branch']]
    assert evidence.status == 'COMPLETED'
    receipt = json.loads(evidence.result)
    assert receipt['draft'] is True and receipt['commit'] == pull['head'] and receipt['branch'] == pull['branch']
    assert receipt['pull_request'] == {
        'number': 17, 'draft': True, 'head': {'sha': pull['head'], 'ref': pull['branch']},
        'base': {'sha': base, 'ref': 'main'},
    }
    diff_provider = FastAPI()

    @diff_provider.get('/repos/owner/repository/pulls/17')
    def read_draft(request: Request):
        assert request.headers['Authorization'] == 'Bearer atlas-private-fixture-secret'
        return pull['response']

    @diff_provider.get('/repos/owner/repository/pulls/17/files')
    def actual_diff(request: Request):
        assert request.headers['Authorization'] == 'Bearer atlas-private-fixture-secret'
        patch = git(remote, 'diff', base, pull['head'], '--', 'report.txt')
        return [{'filename': 'report.txt', 'patch': patch[patch.index('@@'):], 'additions': 1, 'deletions': 1}]

    with TestClient(diff_provider) as github, monkeypatch.context() as scoped_patch:
        def read_pin(host, path, headers, params=None):
            assert host == 'api.github.com'
            result = github.get(path, headers=headers, params=params)
            assert result.status_code == 200
            return result.json()

        scoped_patch.setattr(github_prs, 'request_json', read_pin)
        run_path = f'/api/v1/workflows/executions/{execution.id}'
        projection = client.get(run_path, headers=auth()).json()['step_runs'][0]['pr_evidence']
        published, = [item for item in projection if item['audit_id'] == evidence.id]
        assert published['pull_request'] == receipt['pull_request']
        response = client.get(run_path + '/pr-diff', params={'audit_id': evidence.id}, headers=auth())
        assert response.status_code == 200, response.text
        changed_file, = response.json()['files']
        assert changed_file['path'] == 'report.txt'
        assert '-Initial report' in changed_file['patch'] and '+Updated report' in changed_file['patch']
        assert response.json()['partial'] is False
    before, = client.get(METRICS, headers=auth()).json()['workflows']
    assert (before['pull_requests'], before['merged'], before['unobserved']) == (1, 0, 1)

    git(remote, 'merge', '--no-ff', pull['branch'], '-m', 'Merge fixture pull request')
    merge_sha = git(remote, 'rev-parse', 'HEAD')
    assert git(remote, 'rev-list', '--parents', '-n', '1', merge_sha).split() == [merge_sha, base, pull['head']]
    assert (remote / 'report.txt').read_text(encoding='utf-8') == 'Updated report\n'
    completed = payload(now, sha=pull['head'], branch=pull['branch'], merge_sha=merge_sha)
    merged_at = int(git(remote, 'show', '-s', '--format=%ct', merge_sha))
    completed['pull_request'].update(created_at=stamp(pull['created_at']), updated_at=stamp(merged_at), merged_at=stamp(merged_at))
    for _ in range(2):
        assert deliver(client, completed).status_code == 200
    after, = client.get(METRICS, headers=auth()).json()['workflows']
    assert (after['pull_requests'], after['merged'], after['unobserved']) == (1, 1, 0)
    assert after['average_time_to_merge_seconds'] == merged_at - pull['created_at']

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
        for _ in range(2):
            scan = client.post(f'/api/v1/workflows/executions/{execution.id}/impact/reconcile', headers=auth(),
                               json={'evidence_id': evidence.id, 'revert_candidate_sha': revert_sha})
            assert scan.status_code == 200, scan.text
            assert scan.json()['revert_verified'] is True

    reverted, = client.get(METRICS, headers=auth()).json()['workflows']
    assert (reverted['merged'], reverted['reverted'], reverted['average_time_to_merge_seconds']) == (1, 1, merged_at - pull['created_at'])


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

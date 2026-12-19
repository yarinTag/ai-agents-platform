"""Manual real draft PR publication in an explicitly authorized isolated GitHub repository."""
import base64
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from fastapi import FastAPI, Request
import pytest

from backend.dependencies import get_config_manager
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from integrations import repo_workspace
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_workflow_engine, listen_on_loopback,
)
from poc.tests.test_generic_governance_api import auth, baseline
from poc.tests.test_github_app_live import app_profile
from storage.runtime_settings import OrganizationRuntimeSettings
from workflows.repo_sandbox import require_docker

FILE = 'platform-acceptance.txt'
BEFORE = 'platform-acceptance-before'
AFTER = 'platform-acceptance-after'


def test_real_github_app_draft_publication_and_pinned_diff(baseline, monkeypatch, tmp_path, record_property):
    if os.getenv('GITHUB_APP_TEST_WRITES') != 'isolated-draft-pr-only':
        pytest.skip('Requires explicit isolated repository draft-publication authorization.')
    if os.name != 'posix':
        pytest.fail('Run this acceptance on a POSIX backend with Docker.')
    if not os.getenv('GITHUB_APP_TEST_DRAFT_TARGET') or not os.getenv('GITHUB_APP_TEST_DRAFT_IMAGE'):
        pytest.fail('Provide the exact dedicated repository target and pinned sandbox image.')
    target = json.loads(os.environ['GITHUB_APP_TEST_DRAFT_TARGET'])
    if not isinstance(target, dict) or set(target) != {'repository', 'repository_id', 'ref', 'expected_commit'}:
        pytest.fail('Provide the dedicated repository, numeric ID, base branch and exact expected commit.')
    repository, ref, expected = target['repository'], target['ref'], target['expected_commit']
    repo_workspace.validate_repository_target(repository, ref)
    if (not ref or type(target['repository_id']) is not int or target['repository_id'] <= 0
            or not re.fullmatch('[0-9a-f]{40}', expected)):
        pytest.fail('Provide a valid branch, positive numeric repository ID and full commit SHA.')
    image = os.environ['GITHUB_APP_TEST_DRAFT_IMAGE']
    if not re.fullmatch(r'[^\s]+@sha256:[0-9a-f]{64}', image):
        pytest.fail('The isolated sandbox image must be digest-pinned.')
    require_docker()

    db, client = baseline
    org, department, connector = 'atlas', 'atlas_engineering', 'atlas_github'
    profile = app_profile([target])
    monkeypatch.setenv('PLATFORM_GITHUB_APP_PRIVATE_PROFILES', json.dumps({org: {connector: profile}}))
    monkeypatch.setenv('PLATFORM_REPO_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', image)
    monkeypatch.setattr(repo_workspace, '_ROOT', tmp_path / 'workspaces')
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'false')
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    db.save_mcp_connector({'id': connector, 'name': 'Isolated GitHub draft test', 'provider': 'github',
        'status': 'CONNECTED', 'organization_id': org, 'configuration': {
            'github_auth_mode': 'app', 'allowed_repos': [repository],
        }})
    db.grant_department_mcp_access(department, connector,
        allowed_tools=['clone_repository', 'open_pull_request', 'get_pull_request', 'get_pull_request_diff'],
        organization_id=org)
    OrganizationRuntimeSettings(db, org).save({'runtime_provider': 'direct_anthropic'},
        {'direct_anthropic': 'isolated-draft-model-fixture'}, 'atlas_ORG_ADMIN')
    agent = db.get_agent(department)
    agent.runtime_provider, agent.model, agent.allowed_tools = 'direct_anthropic', 'claude-sonnet-4-6', ['Edit']
    agent.system_prompt = 'Edit the isolated acceptance fixture only.'
    db.save_agent(agent)
    workflow = db.create_workflow(id='live-draft-' + uuid4().hex[:12], name='Isolated draft acceptance',
        department_id=department, organization_id=org, is_active=True, definition_json=json.dumps({'steps': [{
            'key': 'publish', 'agent_id': agent.id, 'prompt_template': 'Update the isolated acceptance fixture.',
            'params': {'workspace': {'connector_id': connector, 'repository': repository, 'mode': 'write',
                                    'ref': ref, 'pr_title': 'Isolated workflow acceptance'},
                       'required_outcome': 'pull_request'},
        }]}))
    record_property('repository', repository)
    record_property('workflow_id', workflow.id)

    provider = FastAPI()
    calls = []

    @provider.post('/v1/messages')
    async def messages(request: Request):
        assert request.headers['x-api-key'] == 'isolated-draft-model-fixture'
        body = await request.json()
        calls.append(body)
        response = {'id': 'draft-model-fixture', 'role': 'assistant', 'usage': {'input_tokens': 12, 'output_tokens': 4}}
        if len(calls) == 1:
            with db._get_connection() as connection:
                row, = connection.execute('SELECT s.task_run_id FROM workflow_step_runs s '
                    'JOIN workflow_executions e ON e.id=s.execution_id WHERE e.workflow_id=?', (workflow.id,))
            workspace = repo_workspace.load_workspace(db, row['task_run_id'])
            assert workspace['commit'] == expected and workspace['repository'] == repository
            assert (Path(workspace['worktree']) / FILE).read_text(encoding='utf-8') == BEFORE + '\n'
            return {**response, 'stop_reason': 'tool_use', 'content': [{
                'type': 'tool_use', 'id': 'edit-fixture', 'name': 'Edit',
                'input': {'file_path': FILE, 'old_string': BEFORE, 'new_string': AFTER}}]}
        assert len(calls) == 2 and body['messages'][-1]['content'][0]['content'] == 'File edited.'
        return {**response, 'stop_reason': 'end_turn',
                'content': [{'type': 'text', 'text': 'Updated the isolated acceptance fixture.'}]}

    with listen_on_loopback(provider) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/v1')
        bus = EventBus()
        configure_runtime(runtime, db, client.app.dependency_overrides[get_config_manager](), EventService(db, bus), bus)
        configure_workflow_engine(db, runtime, client.app)
        try:
            started = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false', headers=auth(), json={})
            assert started.status_code == 200 and started.json()['status'] == 'COMPLETED'
            run_path = f'/api/v1/workflows/executions/{started.json()["id"]}'
            detail = client.get(run_path, headers=auth()).json()
            step, = detail['step_runs']
            published, = [entry for entry in step['pr_evidence'] if entry['operation'] == 'open_pull_request']
            assert published['status'] == 'COMPLETED' and published['draft'] is True
            record_property('draft_number', published['pull_number'])
            record_property('draft_url', f'https://github.com/{repository}/pull/{published["pull_number"]}')
            pin = published['pull_request']
            assert pin['base'] == {'sha': expected, 'ref': ref}
            assert pin['head']['sha'] == published['commit']
            assert pin['head']['ref'].startswith(f'agent/{workflow.id}/')
            record_property('draft_head', pin['head']['sha'])
            diff = client.get(run_path + '/pr-diff', headers=auth(), params={'audit_id': published['audit_id']})
            assert diff.status_code == 200 and diff.json()['partial'] is False
            changed, = diff.json()['files']
            assert changed['path'] == FILE and changed['added_lines'] == changed['removed_lines'] == 1
            assert '-' + BEFORE in changed['patch'] and '+' + AFTER in changed['patch']
            workspace = repo_workspace.load_workspace(db, step['task_run_id'])
            assert workspace['state'] == 'RELEASED' and not Path(workspace['root']).exists()
            assert len(calls) == 2
        finally:
            runtime.shutdown()

"""Chromium acceptance of scoped repository authoring and recorded PR changes."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException, Request, Response
from starlette.middleware.cors import CORSMiddleware

from integrations import github_app_auth, github_prs
from integrations.github_pr_evidence import publication_pin
from poc.tests.test_direct_trace_acceptance import listen_on_loopback
from poc.tests.test_generic_governance_api import TOOLS, auth, baseline
from poc.tests.test_shared_workspace_contract import shared_definition
from poc.tests.test_workflow_repository_browsing import block, evidence, pull


def test_chromium_selects_branch_and_reads_exact_pr_evidence(evidence, monkeypatch):
    origin = os.getenv('WORKFLOW_TRACE_DASHBOARD_ORIGIN')
    if not origin or not os.getenv('WORKFLOW_TRACE_PLAYWRIGHT_MODULE'):
        pytest.skip('Requires a disposable dashboard build and Playwright Chromium.')
    assert origin.startswith('http://127.0.0.1:') and origin.rsplit(':', 1)[1].isdigit()
    db, api = evidence
    org, department, connector = 'atlas', 'atlas_engineering', 'atlas_github'
    repository = 'owner/repository'
    administrator = auth()
    for name in ('engineering', 'finance', 'operations'):
        agent = db.get_agent(f'{org}_{name}')
        agent.system_prompt = 'Read the authorized repository.'
        db.save_agent(agent)
    tools = TOOLS['github'] + ['clone_repository', 'open_pull_request']
    db.grant_department_mcp_access(department, connector, allowed_tools=tools, organization_id=org)
    db.save_mcp_connector({'id': connector, 'name': 'Repository browser fixture', 'organization_id': org,
                          'provider': 'github', 'status': 'CONNECTED',
                          'configuration': {'github_auth_mode': 'app', 'allowed_repos': [repository]}})
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                            serialization.NoEncryption()).decode()
    monkeypatch.setenv('PLATFORM_GITHUB_APP_PRIVATE_PROFILES', json.dumps({org: {connector: {
        'app_id': 71, 'installation_id': 81, 'private_key': pem, 'repositories': {repository: 901},
    }}}))
    block(db, 'clone_repository', branches=['private/review'])
    draft = {**pull(), 'draft': True, 'html_url': f'https://github.com/{repository}/pull/42'}
    db.save_mcp_tool({'id': 'draft_browser_tool', 'connector_id': connector,
                      'name': 'open_pull_request', 'description': 'Publication evidence'})
    db.save_mcp_tool_call({'id': 'call_repo_browser_draft', 'connector_id': connector, 'tool_id': 'draft_browser_tool',
        'agent_id': department, 'task_id': 'evidence_task', 'run_id': 'evidence_task', 'status': 'COMPLETED',
        'arguments': {'repository': repository, 'branch': 'change', 'commit': 'a' * 40},
        'result': json.dumps({'pull_request_number': 42, 'commit': 'a' * 40, 'draft': True,
            'pull_request': publication_pin(draft, repository, 'change', 'a' * 40, 'main')}),
        'started_at': datetime.now().isoformat()})
    workflow = db.create_workflow(id='repository-browser', name='Repository browser', organization_id=org,
        department_id=department, is_active=False, definition_json=json.dumps({'steps': [{
            'key': 'inspect', 'name': 'Inspect', 'agent_id': department, 'prompt_template': 'Inspect.',
            'params': {'workspace': {'connector_id': connector, 'repository': repository,
                                     'ref': 'main', 'mode': 'read'}},
        }]}))
    shared = shared_definition()
    shared['shared_workspace'].update(connector_id=connector, repository=repository)
    for step in shared['steps']:
        step.update(agent_id=department, name=step['key'], prompt_template='Inspect.')
    shared_workflow = db.create_workflow(id='shared-repository-browser', name='Shared repository browser',
        organization_id=org, department_id=department, is_active=False, definition_json=json.dumps(shared))
    issued, calls = [], []
    head = 'a'
    token = 'fixture-repository-browser-token'

    def issue(host, path, headers, *, payload, accepted):
        assert host == 'api.github.com' and path == '/app/installations/81/access_tokens'
        assert headers['Authorization'].startswith('Bearer ey') and accepted == (201,)
        assert payload['repository_ids'] == [901]
        assert payload['permissions'] in ({'contents': 'read'}, {'pull_requests': 'read'})
        issued.append(payload['permissions'])
        return {'token': token, 'expires_at': (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
                'repositories': [{'id': 901, 'full_name': repository}], 'permissions': payload['permissions']}

    def read(host, path, headers, params=None):
        assert host == 'api.github.com' and headers['Authorization'] == 'Bearer ' + token
        calls.append(path)
        if path == '/repos/owner/repository/branches':
            assert params == {'per_page': 100, 'page': 1}
            return [{'name': name} for name in ('main', 'stable', 'private/review')]
        if path == '/repos/owner/repository/pulls/42':
            return pull(head=head)
        assert path == '/repos/owner/repository/pulls/42/files'
        assert params == {'per_page': 100, 'page': 1}
        return [{'filename': 'src/file.py', 'patch': '@@ -1 +1 @@\n-old\n+new',
                 'additions': 1, 'deletions': 1}, {'filename': 'image.bin', 'additions': 0, 'deletions': 0}]

    monkeypatch.setattr(github_app_auth, 'request_json', issue)
    monkeypatch.setattr(github_prs, 'request_json', read)

    @api.app.post('/fixture-repository/{operation}')
    def change(operation: str, request: Request):
        nonlocal head
        if request.headers.get('authorization') != administrator['Authorization']:
            raise HTTPException(404)
        if operation == 'change':
            head = 'c'
        elif operation == 'revoke':
            db.grant_department_mcp_access(department, connector,
                allowed_tools=[tool for tool in tools if tool != 'get_pull_request_diff'], organization_id=org)
        else:
            raise HTTPException(404)
        return Response(status_code=204)

    cors = CORSMiddleware(api.app, allow_origins=[origin], allow_methods=['GET', 'PUT'], allow_headers=['*'])
    with listen_on_loopback(cors) as endpoint:
        helper = Path(__file__).resolve().parents[1] / 'dashboard/tests/workflowRepository.browser.cjs'
        result = subprocess.run(['node', str(helper)], input=json.dumps({
            'appOrigin': origin, 'apiOrigin': endpoint, 'workflowId': workflow.id,
            'sharedWorkflowId': shared_workflow.id,
            'token': administrator['Authorization'].removeprefix('Bearer '),
            'memberToken': auth('MEMBER')['Authorization'].removeprefix('Bearer '),
        }), capture_output=True, text=True, encoding='utf-8', timeout=75, check=False)
        assert result.returncode == 0, result.stderr
    saved = db.get_workflow(workflow.id)
    assert saved.revision == workflow.revision + 1
    assert json.loads(saved.definition_json)['steps'][0]['params']['workspace']['ref'] == 'stable'
    saved_shared = db.get_workflow(shared_workflow.id)
    assert saved_shared.revision == shared_workflow.revision + 1
    assert json.loads(saved_shared.definition_json)['shared_workspace']['ref'] == 'stable'
    assert {'contents': 'read'} in issued and {'pull_requests': 'read'} in issued
    assert calls.count('/repos/owner/repository/pulls/42/files') == 1

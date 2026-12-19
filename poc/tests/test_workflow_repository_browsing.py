"""Real SQLite and HTTP route coverage with recorded GitHub response shapes."""
import json
from datetime import datetime, timedelta

import pytest
from governance.models import PolicyDocument
from governance.store import capture, save
from integrations import github_prs
from integrations.github_pr_evidence import publication_pin
from poc.tests.test_generic_governance_api import TOOLS, auth, baseline
from runtime.models import AgentRun, TaskStatus

BRANCHES = '/api/v1/mcp/connectors/atlas_github/repos/owner/repository/branches'
DIFF = '/api/v1/workflows/executions/evidence_exec/pr-diff'
AUDIT = {'audit_id': 'call_exec_pr'}
PAT = 'Bearer atlas-private-fixture-secret'


def block(db, operation, **selector):
    policy = PolicyDocument(rules=[{'id': 'stop_read', 'effect': 'deny',
        'capability_id': 'github.' + operation, 'connector_id': 'atlas_github',
        'resource_type': 'repository', 'resource_ids': ['owner/repository'], **selector}])
    save(db, 'atlas', 'department', 'atlas_engineering', policy, 0, 'atlas_ORG_ADMIN')


def test_branch_discovery_is_exact_filtered_and_revocable(baseline, monkeypatch):
    db, client = baseline
    calls = []

    def response(host, path, headers, params=None):
        assert host == 'api.github.com' and path == '/repos/owner/repository/branches'
        assert headers['Authorization'] == PAT
        calls.append(params)
        if params['page'] == 1:
            return [{'name': 'main'}] * 100
        return [{'name': 'stable'}, {'name': 'private/review'}, {'name': 'unsafe/../ref'}]

    monkeypatch.setattr(github_prs, 'request_json', response)
    assert client.get(BRANCHES, headers=auth('MEMBER')).status_code == 404
    db.grant_department_mcp_access('atlas_engineering', 'atlas_github', allowed_tools=['clone_repository'],
                                   organization_id='atlas')
    db.grant_department_mcp_access('atlas_finance', 'atlas_github', allowed_tools=['get_pull_request'],
                                   organization_id='atlas')
    block(db, 'clone_repository', branches=['private/review'])
    assert client.get(BRANCHES, headers=auth('MEMBER', 'boreal')).status_code == 404
    assert client.get(BRANCHES, headers=auth(department='finance')).status_code == 404
    assert client.get(BRANCHES.replace('/repository/', '/unconfigured/'), headers=auth()).status_code == 404
    assert not calls
    result = client.get(BRANCHES, headers=auth('MEMBER'))
    assert result.status_code == 200, result.text
    assert result.headers['cache-control'] == 'no-store'
    assert result.json() == {'branches': ['main', 'stable'], 'partial': True}
    assert calls == [{'per_page': 100, 'page': 1}, {'per_page': 100, 'page': 2}]

    def revoke(*args):
        db.grant_department_mcp_access('atlas_engineering', 'atlas_github',
                                       allowed_tools=TOOLS['github'], organization_id='atlas')
        return [{'name': 'main'}]

    monkeypatch.setattr(github_prs, 'request_json', revoke)
    assert client.get(BRANCHES, headers=auth('MEMBER')).status_code == 404


def pull(head='a', base='b'):
    return {'number': 42, 'changed_files': 2, 'updated_at': '2026-01-01T12:00:00Z',
            'head': {'sha': head * 40, 'ref': 'change', 'repo': {'full_name': 'owner/repository'}},
            'base': {'sha': base * 40, 'ref': 'main', 'repo': {'full_name': 'owner/repository'}}}


def test_publication_pin_uses_verified_provider_head_and_base():
    row = {**pull(), 'draft': True, 'html_url': 'https://github.com/owner/repository/pull/42'}
    assert publication_pin(row, 'owner/repository', 'change', 'a' * 40, 'main') == {
        'number': 42, 'draft': True, 'head': {'sha': 'a' * 40, 'ref': 'change'},
        'base': {'sha': 'b' * 40, 'ref': 'main'},
    }
    for invalid in (
        {**row, 'draft': False}, {**row, 'number': True}, {**row, 'html_url': 'https://example.invalid/pull/42'},
        {**row, 'head': {**row['head'], 'sha': 'c' * 40}}, {**row, 'head': None},
        {**row, 'base': {**row['base'], 'ref': 'other'}},
        {**row, 'base': {**row['base'], 'repo': {'full_name': 'owner/other'}}},
    ):
        assert publication_pin(invalid, 'owner/repository', 'change', 'a' * 40, 'main') is None


@pytest.fixture
def evidence(baseline):
    db, client = baseline
    now = datetime.now()
    db.create_workflow(id='evidence_wf', name='Evidence', organization_id='atlas',
                       department_id='atlas_engineering', definition_json='{"steps":[]}', is_active=False)
    for identifier in ('evidence_exec', 'other_exec'):
        db.create_workflow_execution(execution_id=identifier, workflow_id='evidence_wf',
                                    trigger_type='MANUAL', department_id='atlas_engineering', status='COMPLETED')
    task = AgentRun(run_id='evidence_task', agent_id='atlas_engineering', prompt='Evidence',
                    status=TaskStatus.COMPLETED, created_at=now, organization_id='atlas', project_id=None)
    db.save_task_run(task)
    db.save_workflow_step_run({'id': 'evidence_step', 'execution_id': 'evidence_exec', 'step_key': 'work',
        'agent_id': 'atlas_engineering', 'task_run_id': task.run_id, 'status': 'COMPLETED',
        'started_at': now.isoformat(), 'completed_at': None, 'input_data': '', 'output_data': '',
        'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0})
    db.save_mcp_tool({'id': 'diff_tool', 'connector_id': 'atlas_github',
                     'name': 'get_pull_request_diff', 'description': 'Diff evidence'})
    db.save_mcp_tool_call({'id': AUDIT['audit_id'], 'connector_id': 'atlas_github', 'tool_id': 'diff_tool',
        'agent_id': 'atlas_engineering', 'task_id': task.run_id, 'status': 'COMPLETED', 'run_id': task.run_id,
        'arguments': {'repository': 'owner/repository'}, 'result': json.dumps({'pull_request': pull()}),
        'started_at': now.isoformat()})
    frozen = capture(db, 'atlas', 'atlas_engineering')
    subject = {'repository': 'owner/repository', 'pull_number': 42, 'head_sha': 'a' * 40, 'base_sha': 'b' * 40,
               'target_ref': 'main', 'agent_id': 'atlas_engineering', 'connector_id': 'atlas_github'}
    with db._get_connection() as conn:
        conn.execute('INSERT INTO workflow_execution_tool_contexts(execution_id,context_json) VALUES (?,?)',
                     ('evidence_exec', json.dumps({'governance': frozen})))
        conn.execute('''INSERT INTO workflow_approvals
            (id,execution_id,step_run_id,task_id,organization_id,department_id,workflow_revision,status,
             config_json,subjects_json,report,created_at,expires_at) VALUES
            ('pr_gate','evidence_exec','evidence_step','evidence_task','atlas','atlas_engineering',1,
             'PENDING','{}',?,'Review',?,?)''',
            (json.dumps([subject]), now.isoformat(), (now + timedelta(hours=1)).isoformat()))
    return db, client


class GitHubEvidence:
    def __init__(self, after_files=lambda: None, end_head='a'):
        self.calls = []
        self.after_files = after_files
        self.end_head = end_head

    def __call__(self, host, path, headers, params=None):
        assert host == 'api.github.com' and headers['Authorization'] == PAT
        assert path in ('/repos/owner/repository/pulls/42', '/repos/owner/repository/pulls/42/files')
        self.calls.append(path)
        if path.endswith('/files'):
            assert params == {'per_page': 100, 'page': 1}
            self.after_files()
            return [{'filename': 'src/file.py', 'patch': '@@ -1 +1 @@\n-old\n+new',
                     'additions': 1, 'deletions': 1, 'provider_secret': 'excluded'},
                    {'filename': 'image.bin', 'additions': 0, 'deletions': 0}]
        return pull(head=self.end_head if len(self.calls) == 3 else 'a')


def test_diff_reads_only_bound_evidence_and_projects_patches(evidence, monkeypatch):
    _, client = evidence
    provider = GitHubEvidence()
    monkeypatch.setattr(github_prs, 'request_json', provider)
    assert client.get(DIFF, headers=auth(), params={**AUDIT, 'approval_id': 'pr_gate', 'subject_index': 0}).status_code == 422
    assert client.get(DIFF, headers=auth(), params={'approval_id': 'pr_gate'}).status_code == 422
    assert client.get(DIFF, headers=auth(org='boreal'), params=AUDIT).status_code == 404
    assert client.get(DIFF, headers=auth(department='finance'), params=AUDIT).status_code == 404
    assert client.get(DIFF.replace('evidence_exec', 'other_exec'), headers=auth(), params=AUDIT).status_code == 404
    assert client.get(DIFF, headers=auth(), params={'approval_id': 'pr_gate', 'subject_index': 1}).status_code == 404
    assert provider.calls == []
    for proof in (AUDIT, {'approval_id': 'pr_gate', 'subject_index': 0}):
        provider.calls.clear()
        value = client.get(DIFF, headers=auth('MEMBER'), params=proof)
        assert value.status_code == 200, value.text
        assert value.headers['cache-control'] == 'no-store'
        assert value.json() == {'files': [
            {'path': 'src/file.py', 'patch': '@@ -1 +1 @@\n-old\n+new', 'added_lines': 1, 'removed_lines': 1},
            {'path': 'image.bin', 'patch': None, 'added_lines': 0, 'removed_lines': 0}], 'partial': True}
        assert len(provider.calls) == 3


def test_diff_discards_patches_on_revision_change_during_fetch(evidence, monkeypatch):
    _, client = evidence
    monkeypatch.setattr(github_prs, 'request_json', GitHubEvidence(end_head='c'))
    response = client.get(DIFF, headers=auth(), params=AUDIT)
    assert response.status_code == 409 and '+new' not in response.text


def test_diff_rechecks_current_dependent_policy_after_provider_read(evidence, monkeypatch):
    db, client = evidence
    provider = GitHubEvidence(after_files=lambda: block(db, 'get_pull_request'))
    monkeypatch.setattr(github_prs, 'request_json', provider)
    response = client.get(DIFF, headers=auth(), params=AUDIT)
    assert response.status_code == 404 and '+new' not in response.text
    assert len(provider.calls) == 2


def test_diff_does_not_override_frozen_policy(evidence, monkeypatch):
    db, client = evidence
    block(db, 'get_pull_request_diff')
    frozen = capture(db, 'atlas', 'atlas_engineering')
    with db._get_connection() as conn:
        conn.execute('UPDATE workflow_execution_tool_contexts SET context_json=? WHERE execution_id=?',
                     (json.dumps({'governance': frozen}), 'evidence_exec'))
    save(db, 'atlas', 'department', 'atlas_engineering', PolicyDocument(), 1, 'atlas_ORG_ADMIN')
    provider = GitHubEvidence()
    monkeypatch.setattr(github_prs, 'request_json', provider)
    assert client.get(DIFF, headers=auth(), params=AUDIT).status_code == 404
    assert not provider.calls


def test_diff_rejects_malformed_provider_evidence(evidence, monkeypatch):
    _, client = evidence
    monkeypatch.setattr(github_prs, 'request_json', lambda *args: {**pull(), 'base': 'invalid'})
    assert client.get(DIFF, headers=auth(), params=AUDIT).status_code == 502

"""Offline review policy contracts; no provider, database or model substitutes."""
import json
import sqlite3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from integrations.github_pr_evidence import collect, review_requirement
from integrations.github_prs import GitHubReads
from integrations.github_prs import readiness_blockers
from integrations.pr_approval_policy import review_satisfied
from integrations.pr_approval_policy import pinned_subjects
from backend.api.workflow_pr_evidence import step_pr_evidence
from runtime.models import TaskStatus
from poc.tests.test_generic_governance_api import baseline
from poc.tests.test_workflow_pr_approvals import state


@pytest.mark.parametrize('user,exempt', [
    ({'login': 'dependabot[bot]', 'type': 'Bot'}, True),
    ({'login': 'dependabot[bot]', 'type': 'User'}, False),
    ({'login': 'dependabot[bot]'}, False),
    ({'login': 'dependabot', 'type': 'Bot'}, False),
    ({'login': 'other[bot]', 'type': 'Bot'}, False),
    ({}, False),
    ('malformed', False), ([], False), (None, False),
])
def test_dependabot_exemption_requires_exact_provider_identity(user, exempt):
    approved, satisfied, reason = review_requirement(
        {'user': user}, [], {'required_approvals': 2})
    assert approved is False
    assert satisfied is exempt
    assert reason == ('dependabot' if exempt else None)


def test_ordinary_review_count_and_legacy_evidence_remain_required():
    row = {'user': {'login': 'developer', 'type': 'User'}}
    assert review_requirement(row, [{'trusted_approval': True}],
                              {'required_approvals': 2}) == (False, False, None)
    assert review_requirement(row, [{'trusted_approval': True}],
                              {'required_approvals': 1}) == (True, True, None)
    assert review_satisfied({'review_approved': True})
    assert not review_satisfied({'review_approved': False})
    assert not review_satisfied({})
    assert review_satisfied({'review_approved': False, 'review_requirement_satisfied': True})
    assert not review_satisfied({'review_approved': True, 'review_requirement_satisfied': False})


def test_dependabot_exemption_does_not_remove_change_requests_or_ci_blockers():
    row = {'user': {'login': 'dependabot[bot]', 'type': 'Bot'}}
    reviews = [{'trusted_approval': False, 'state': 'CHANGES_REQUESTED'}]
    assert review_requirement(row, reviews, {'required_approvals': 1})[1]
    pull = {'state': 'open', 'draft': False, 'mergeable': True, 'mergeable_state': 'clean'}
    blockers = readiness_blockers(pull, False, False, False, reviews)
    assert 'A reviewer requested changes' in blockers
    assert 'CI is missing, pending or unsuccessful' in blockers


@pytest.mark.parametrize('changes,mutation,ready', [(False, False, True), (True, False, False), (False, True, False)])
def test_collect_with_real_sqlite_and_fastapi_evidence_replay(tmp_path, changes, mutation, ready):
    """Offline contract replay; no claim of live GitHub/provider acceptance."""
    path = tmp_path / 'evidence.db'
    head, base = 'a' * 40, 'b' * 40
    pull = {'number': 7, 'user': {'login': 'dependabot[bot]', 'type': 'Bot'},
        'state': 'open', 'draft': False, 'merged': False, 'mergeable': True, 'mergeable_state': 'clean',
        'changed_files': 0, 'head': {'sha': head, 'ref': 'dependency', 'repo': {'full_name': 'owner/repo'}},
        'base': {'sha': base, 'ref': 'master', 'repo': {'full_name': 'owner/repo'}}}
    values = {
        'pulls/7': pull, 'pulls/7/files': [],
        f'commits/{head}/check-runs': {'check_runs': [{'id': 1, 'name': 'CI', 'app': {'id': 1},
            'head_sha': head, 'status': 'completed', 'conclusion': 'success'}]},
        f'commits/{head}/statuses': [], 'rules/branches/master': [],
        'branches/master': {'protected': True, 'commit': {'sha': base}},
        'branches/master/protection': {'required_status_checks': {'strict': True, 'contexts': ['CI'], 'checks': []},
            'enforce_admins': {'enabled': True}, 'required_pull_request_reviews': {'required_approving_review_count': 1}},
        f'compare/{base}...{head}': {'behind_by': 0, 'merge_base_commit': {'sha': base}, 'status': 'ahead'},
        'pulls/7/reviews': ([{'id': 1, 'state': 'CHANGES_REQUESTED', 'user': {'login': 'reviewer'},
            'commit_id': head, 'submitted_at': '2026-12-04T00:00:00Z'}] if changes else [])}
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE evidence (route TEXT PRIMARY KEY,body TEXT,reads INTEGER DEFAULT 0)')
        conn.executemany('INSERT INTO evidence(route,body) VALUES (?,?)',
                         [(route, json.dumps(value)) for route, value in values.items()])
    app = FastAPI()
    @app.get('/{route:path}')
    def read(route: str):
        with sqlite3.connect(path) as conn:
            body, reads = conn.execute('SELECT body,reads FROM evidence WHERE route=?', (route,)).fetchone()
            conn.execute('UPDATE evidence SET reads=reads+1 WHERE route=?', (route,))
            body = json.loads(body)
            if mutation and route == 'pulls/7' and reads:
                body['user'] = {'login': 'developer', 'type': 'User'}
            return body
    with TestClient(app) as http:
        class Replay:
            repository = 'owner/repo'
            pages = GitHubReads.pages
            def get(self, suffix, params=None):
                response = http.get('/' + suffix, params=params)
                response.raise_for_status()
                return response.json()
        result = collect(Replay(), 7)
    assert result['candidate_ready'] is ready
    assert result['review_approved'] is False
    if changes:
        assert 'A reviewer requested changes' in result['blockers']
    if mutation:
        assert result['partial'] and result['review_requirement_satisfied'] is False
    else:
        assert result['review_exemption'] == 'dependabot'


@pytest.mark.parametrize('fields,eligible', [
    ({'review_approved': False, 'review_requirement_satisfied': True, 'review_exemption': 'dependabot'}, True),
    ({'review_approved': True}, True), ({'review_approved': False}, False),
    ({'review_approved': True, 'review_requirement_satisfied': False}, False)])
def test_persisted_review_policy_and_api_projection(state, fields, eligible):
    db, _ = state
    db.save_mcp_connector({'id': 'github', 'name': 'GitHub', 'provider': 'github', 'organization_id': 'own'})
    db.save_mcp_tool({'id': 'reviewtool', 'connector_id': 'github', 'name': 'get_pull_request_review', 'description': 'Review'})
    task = db.get_task_run('task')
    task.run_id, task.status = 'reviewtask', TaskStatus.COMPLETED
    db.save_task_run(task)
    with db._get_connection() as conn:
        conn.execute("INSERT INTO workflow_step_runs(id,execution_id,step_key,agent_id,status,task_run_id) "
                     "VALUES ('source','exec','review','agent','COMPLETED','reviewtask')")
    facts = {'repository': 'owner/repo', 'candidate_ready': True, 'partial': False, 'evidence_version': 2,
        'base_up_to_date': True, 'required_checks_satisfied': True, **fields,
        'pull_request': {'number': 7, 'head': {'sha': 'a' * 40}, 'base': {'sha': 'b' * 40},
            'url': 'https://github.com/owner/repo/pull/7', 'author': 'dependabot[bot]'}}
    db.save_mcp_tool_call({'id': 'call_exec_receipt', 'connector_id': 'github', 'tool_id': 'reviewtool',
        'agent_id': 'agent', 'task_id': 'reviewtask', 'run_id': 'reviewtask', 'status': 'COMPLETED',
        'arguments': json.dumps({'repository': 'owner/repo'}), 'result': json.dumps(facts)})
    assert bool(pinned_subjects(db, 'exec', 'review')) is eligible
    projected = step_pr_evidence(db, {'task_run_id': 'reviewtask', 'agent_id': 'agent'}, 'own')[0]
    for key, value in fields.items():
        assert projected[key] == value

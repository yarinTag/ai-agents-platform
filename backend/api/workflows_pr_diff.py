"""Read GitHub patches only for revision-pinned, server-recorded PR evidence."""
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from ..dependencies import get_db_manager
from ..security.identity import load_actor
from ..security.resource_access import Resources
from .workflow_pr_evidence import step_pr_evidence
from .workflows_approvals import _row
from governance.policy import decide
from integrations.github_app_auth import PR_ACCESS
from integrations.github_pr_evidence import SHA, file_evidence, pinned_pull
from integrations.github_prs import GitHubReads
from integrations.tool_definitions import ToolAccessError, valid_repository
from integrations.tool_scopes import execution_context

router = APIRouter()


def _audit_subject(db, execution_id, audit_id, organization_id):
    with db._get_connection() as conn:
        steps = conn.execute('''SELECT s.task_run_id,s.agent_id FROM workflow_step_runs s
            JOIN mcp_tool_calls c ON c.task_id=s.task_run_id AND c.agent_id=s.agent_id
            WHERE s.execution_id=? AND c.id=?
            AND (SELECT COUNT(*) FROM workflow_step_runs other WHERE other.task_run_id=c.task_id)=1
            LIMIT 2''', (execution_id, audit_id)).fetchall()
    if len(steps) != 1:
        return None
    entries = step_pr_evidence(db, dict(steps[0]), organization_id, audit_id=audit_id)
    if not entries or entries[0]['status'] != 'COMPLETED':
        return None
    entry = entries[0]
    pull = entry.get('pull_request', {})
    head, base = pull.get('head', {}), pull.get('base', {})
    return {'connector_id': entry['connector_id'], 'agent_id': entry['agent_id'],
            'repository': entry['repository'], 'pull_number': pull.get('number'),
            'head_sha': head.get('sha'), 'base_sha': base.get('sha'), 'target_ref': base.get('ref')}


def _approval_subject(db, execution_id, approval_id, subject_index, org, department):
    row = _row(db, execution_id, approval_id)
    if not row or row['organization_id'] != org or row['department_id'] != department:
        return None
    subjects = json.loads(row['subjects_json'])
    if isinstance(subjects, list) and subject_index < len(subjects):
        return subjects[subject_index]
    return None


def _valid_subject(subject):
    return (isinstance(subject, dict)
            and all(isinstance(subject.get(key), str) and subject[key] for key in
                    ('connector_id', 'agent_id', 'repository', 'head_sha', 'base_sha', 'target_ref'))
            and valid_repository(subject['repository'])
            and type(subject.get('pull_number')) is int and 0 < subject['pull_number'] < 2**53
            and SHA.fullmatch(subject['head_sha']) and SHA.fullmatch(subject['base_sha']))


def _patches(files, partial):
    result = []
    partial |= len(files) > 300
    for file in files[:300]:
        name = file['filename']
        if not isinstance(name, str) or not 0 < len(name) <= 4096:
            partial = True
            continue
        added, removed = file['additions'], file['deletions']
        if any(type(count) is not int or not 0 <= count < 2**53 for count in (added, removed)):
            partial = True
            continue
        result.append({'path': name, 'patch': file['patch'], 'added_lines': added, 'removed_lines': removed})
    return {'files': result, 'partial': partial}


def _read_pin(client, number):
    try:
        return pinned_pull(client, number)
    except (AttributeError, TypeError):
        raise ToolAccessError('Unexpected nested PR response.') from None


@router.get('/executions/{execution_id}/pr-diff')
def get_workflow_pr_diff(execution_id: str, request: Request, response: Response,
                         audit_id: str | None = Query(default=None, min_length=1, max_length=150),
                         approval_id: str | None = Query(default=None, min_length=1, max_length=150),
                         subject_index: int | None = Query(default=None, ge=0, lt=10),
                         db=Depends(get_db_manager)):
    if (audit_id is None) == (approval_id is None) or (approval_id is None) != (subject_index is None):
        raise HTTPException(422, 'Choose one audit record or one approval subject.')

    def scoped():
        expires = (getattr(request.state, 'user', None) or {}).get('exp')
        actor = load_actor(request, db)
        if not actor.user_id or not isinstance(expires, (int, float)) or time.time() >= expires:
            raise HTTPException(401, 'A current user session is required.')
        resources = Resources(actor)
        execution = resources.require('execution', execution_id)
        department = execution.department_id
        context = execution_context(db, execution_id) or {}
        frozen = context.get('governance')
        subject = (_audit_subject(db, execution_id, audit_id, actor.organization_id) if audit_id else
                   _approval_subject(db, execution_id, approval_id, subject_index, actor.organization_id, department))
        if not isinstance(frozen, dict) or not _valid_subject(subject):
            raise HTTPException(404, 'Revision-pinned PR evidence is unavailable.')
        connector = resources.require('connector', subject['connector_id'])
        decision = decide(db, actor.organization_id, department, connector.id,
                          'github.get_pull_request_diff', subject['repository'], user_id=actor.user_id,
                          agent_id=subject['agent_id'], workflow_id=execution.workflow_id, purpose='authoring',
                          branch=subject['target_ref'], frozen=frozen)
        if decision['decision'] != 'allowed':
            raise HTTPException(404, 'PR evidence is unavailable in the authorized scope.')
        return subject, connector

    subject, _ = scoped()

    def authorize():
        current, connector = scoped()
        if current != subject:
            raise HTTPException(409, 'The stored PR evidence changed.')
        return connector

    try:
        client = GitHubReads(subject['repository'], authorize, PR_ACCESS)
        number = subject['pull_number']
        row, pull = _read_pin(client, number)
        if (pull['head']['sha'] != subject['head_sha'] or pull['base']['sha'] != subject['base_sha']
                or pull['base']['ref'] != subject['target_ref']):
            raise HTTPException(409, 'The PR revisions no longer match the recorded evidence.')
        files, partial = file_evidence(client, number, row)
        end_row, end = _read_pin(client, number)
        if (end['head'] != pull['head'] or end['base'] != pull['base']
                or end_row.get('updated_at') != row.get('updated_at')
                or end_row.get('changed_files') != row.get('changed_files')):
            raise HTTPException(409, 'The PR changed while reading its diff.')
        result = _patches(files, partial)
        client.authorize()
    except ToolAccessError:
        raise HTTPException(502, 'Unable to read the PR diff from GitHub.') from None
    response.headers['Cache-Control'] = 'no-store'
    return result

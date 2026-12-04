"""Server-owned publish and read-only reconciliation for verified workspaces."""
import hashlib
from types import SimpleNamespace

from governance.enforcement import require_capability
from storage.shared_workspace_publication import WorkspacePublication
from workflows.shared_workspace_approval import require_claimed_approval

from .repo_cache import _lock
from .repo_workspace import RepositoryWorkspace, _token, authorize_workspace
from .shared_workspace_commit import build_workspace_commit
from .shared_workspace_github import create_draft, find_draft, push_candidate, require_remote_ref
from .shared_workspace_tree import WorkspaceTree
from .tool_definitions import ensure_tools
from .tool_scopes import agent_tool_allowed
from .workflow_secrets import resolve_workflow_secrets


def _authority(controller, row, step_key, approval_step):
    def check(required):
        require_claimed_approval(controller, row, approval_step, step_key, required)

    authority, token = controller._authorized(
        row['execution_id'], row['organization_id'], publisher=step_key, base_branch=row['base_branch'],
        approval_step=approval_step, approval_check=check if approval_step is not None else None,
    )
    agent_id = authority.pop('publisher_agent')
    checks = authority.pop('required_checks')
    if any(row[name] != value for name, value in authority.items()):
        raise ValueError('Shared publication ownership changed.')
    controller.verifications.require_passed(row, checks)
    return agent_id, token


def _reserve(controller, journal, row, path, step_key, task_id, approval_step):
    if row['state'] != 'READY' or row['writer_attempt'] or not row['frozen_digest']:
        raise ValueError('Shared publication requires an active frozen revision.')
    controller._require_files(row, path)
    agent_id, token = _authority(controller, row, step_key, approval_step)
    workflow = controller.db.get_workflow(row['workflow_id'])
    values = resolve_workflow_secrets(controller.db, workflow)
    generation = row['generation']
    expected = WorkspaceTree(row['base_commit'], row['frozen_digest'], row['frozen_files'], row['frozen_bytes'])
    candidate = build_workspace_commit(path, path / f'revision-{generation}', expected,
                                       title='Verified workflow changes', secret_values=(*values.values(), token))
    if _authority(controller, row, step_key, approval_step) != (agent_id, token):
        raise ValueError('Shared publication authority changed while building the commit.')
    key = hashlib.sha256(f'{row["organization_id"]}\0{row["execution_id"]}'.encode()).hexdigest()
    journal.reserve(row, step_key=step_key, publisher_agent_id=agent_id, publisher_task_id=task_id,
                    branch=f'agent/shared/{key}', candidate=candidate)
    return journal.get(row['execution_id'], row['organization_id'])


def _confirmed(intent):
    return {'commit': intent['commit_oid'], 'branch': intent['branch'],
            'pull_request_number': intent['pull_request_number'],
            'pull_request_url': intent['pull_request_url'], 'draft': True}


def publish_shared_workspace(controller, execution_id, organization_id, step_key, task_id, *, approval_step=None):
    """Grant first dispatch only. In-flight outcomes require read reconciliation."""
    path, lock = controller._paths(execution_id, organization_id)
    journal = WorkspacePublication(controller.db)
    with _lock(lock):
        row = controller._record(execution_id, organization_id, path)
        intent = journal.get(execution_id, organization_id)
        if intent is None:
            intent = _reserve(controller, journal, row, path, step_key, task_id, approval_step)
        agent_id, token = _authority(controller, row, step_key, approval_step)
        if (intent['step_key'] != step_key or intent['publisher_agent_id'] != agent_id
                or intent['publisher_task_id'] != task_id
                or any(intent[key] != row[key] for key in (
                    'generation', 'frozen_digest', 'connector_id', 'repository', 'base_commit', 'base_branch'
                ))):
            raise ValueError('Requested publication differs from the durable intent.')
        state = intent['state']
        if state == 'PR_CONFIRMED':
            return _confirmed(intent)
        if state in ('PUSH_IN_FLIGHT', 'PR_IN_FLIGHT'):
            raise ValueError('Shared publication outcome is unknown. Reconcile before continuing.')
        if state == 'PREPARED':
            controller._require_files(row, path)
            require_remote_ref(intent, token, base=True)
            if _authority(controller, row, step_key, approval_step) != (agent_id, token):
                raise ValueError('Shared publication authority changed before push.')
            journal.start_push(intent)
            push_candidate(path, intent, token)
            if _authority(controller, row, step_key, approval_step) != (agent_id, token):
                raise ValueError('Shared publication authority changed after push.')
            journal.confirm_push(intent, require_remote_ref(intent, token))

        require_remote_ref(intent, token)
        require_remote_ref(intent, token, base=True)
        if _authority(controller, row, step_key, approval_step) != (agent_id, token):
            raise ValueError('Shared publication authority changed before PR creation.')
        journal.start_pr(intent)
        proof = create_draft(intent, token)
        journal.confirm_pr(intent, **proof)
        if _authority(controller, row, step_key, approval_step) != (agent_id, token):
            raise ValueError('Shared publication authority changed after Draft PR creation.')
        return _confirmed(journal.get(execution_id, organization_id))


def _reconciliation_token(controller, row, intent):
    db = controller.db
    workflow = db.get_workflow(row['workflow_id'])
    if (not workflow or workflow.organization_id != row['organization_id']
            or workflow.department_id != row['department_id'] or workflow.revision != row['workflow_revision']):
        raise ValueError('Shared publication reconciliation authority changed.')
    config = RepositoryWorkspace(connector_id=intent['connector_id'], repository=intent['repository'],
                                 ref=intent['base_branch'])
    step = SimpleNamespace(agent_id=intent['publisher_agent_id'])
    connector, agent = authorize_workspace(db, row['execution_id'], step, config)
    if intent['state'] == 'PR_IN_FLIGHT':
        operation = 'list_pull_requests'
        permission = db.check_department_mcp_permission(row['department_id'], connector.id, operation)
        if not permission.get('allowed') or not agent_tool_allowed(
            db, agent, connector, ensure_tools(db, connector)[operation]
        ):
            raise ValueError('Shared publication requires permission to reconcile the Draft PR.')
        require_capability(db, row['execution_id'], agent, connector, operation, intent['repository'])
    return _token(connector)


def reconcile_shared_publication(controller, execution_id, organization_id, *, authorize_operator):
    """Observe an in-flight effect without reissuing it, even after local cleanup."""
    path, lock = controller._paths(execution_id, organization_id)
    journal = WorkspacePublication(controller.db)
    with _lock(lock):
        row = controller._record(execution_id, organization_id, path)
        intent = journal.get(execution_id, organization_id)
        if intent is None or intent['state'] not in ('PUSH_IN_FLIGHT', 'PR_IN_FLIGHT'):
            raise ValueError('Shared publication has no in-flight effect to reconcile.')
        if any(intent[key] != row[key] for key in (
            'generation', 'frozen_digest', 'connector_id', 'repository', 'base_commit', 'base_branch'
        )):
            raise ValueError('Reconciliation intent does not match the owning execution.')
        authorize_operator()
        token = _reconciliation_token(controller, row, intent)
        observed_commit = require_remote_ref(intent, token)
        if intent['state'] == 'PUSH_IN_FLIGHT':
            authorize_operator()
            if _reconciliation_token(controller, row, intent) != token:
                raise ValueError('Shared reconciliation authority changed.')
            journal.confirm_push(intent, observed_commit)
        else:
            authorize_operator()
            proof = find_draft(intent, token)
            authorize_operator()
            if _reconciliation_token(controller, row, intent) != token:
                raise ValueError('Shared reconciliation authority changed.')
            journal.confirm_pr(intent, **proof)
        return journal.get(execution_id, organization_id)['state']

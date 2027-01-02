"""Read-only provider observations for an existing attempt. Never creates a branch or PR."""
from types import SimpleNamespace
from urllib.parse import quote

from governance.policy import decide
from storage import workspace_effects
from .github_prs import GitHubReads
from .repo_workspace import RepositoryWorkspace, authorize_workspace
from .tool_scopes import execution_context


def _scope(db, execution_id, step_id, operator, authorize_operator, *, download=False):
    authorize_operator()
    with db._get_connection() as conn:
        row = conn.execute("""SELECT s.task_run_id,s.agent_id,s.step_key,w.organization_id,w.id AS workflow_id,
            x.department_id FROM workflow_step_runs s JOIN workflow_executions x ON x.id=s.execution_id
            JOIN workflows w ON w.id=x.workflow_id AND w.department_id=x.department_id
            WHERE s.id=? AND s.execution_id=? AND w.organization_id=?""",
            (step_id, execution_id, operator.organization_id)).fetchone()
        if not row:
            raise ValueError('No scoped step.')
        effect = workspace_effects.evidence(conn, execution_id, row['task_run_id'], row['step_key'])
    if not effect or (not download and 'UNKNOWN' not in (effect['push'], effect['draft'])):
        raise ValueError('No unresolved request.')
    meta = effect['manifest']
    gitlab = meta.get('provider')=='gitlab'
    config = RepositoryWorkspace(connector_id=meta['connector_id'], repository=meta['repository'],
                                 provider=meta.get('provider','github'),
                                 ref=meta['base_branch'])
    step = SimpleNamespace(agent_id=row['agent_id'])
    draft = not download and effect['draft'] == 'UNKNOWN'

    def authorize():
        authorize_operator()
        connector, agent = authorize_workspace(db, execution_id, step, config)
        frozen = (execution_context(db, execution_id) or {}).get('governance')
        if not isinstance(frozen, dict):
            raise ValueError('No frozen policy.')
        capabilities = ['github.clone_repository', 'github.get_pull_request'] if draft else ['github.clone_repository']
        if gitlab:
            from .gitlab_drafts import target_for,binding
            target = target_for(connector,config.repository)
            if binding(target)!=meta['source_sha256'] or target.project_id!=meta['project_id']:
                raise ValueError('Original GitLab target unavailable.')
            capabilities = ['gitlab.clone_repository']+(['gitlab.open_pull_request'] if draft else [])
        for capability in capabilities:
            decision = decide(db, row['organization_id'], row['department_id'], config.connector_id,
                              capability, config.repository, user_id=operator.user_id, agent_id=agent.id,
                              workflow_id=row['workflow_id'], purpose='authoring', branch=config.ref, frozen=frozen)
            if decision['decision'] != 'allowed':
                raise ValueError('Reconciliation outside current scope.')
        return connector

    return effect,config,draft,authorize,row


def retained_patch(db,execution_id,step_id,operator,authorize_operator):
    effect,_,_,authorize,row = _scope(db,execution_id,step_id,operator,authorize_operator,download=True)
    authorize()
    with db._get_connection() as conn:
        conn.execute('BEGIN')
        payload = workspace_effects.read_patch(conn,execution_id,row['task_run_id'],row['step_key'],
                                                effect['operation_id'])
    authorize()
    return payload,effect['manifest']['diff_sha256']


def reconcile(db,execution_id,step_id,operator,authorize_operator):
    effect,config,draft,authorize,_ = _scope(db,execution_id,step_id,operator,authorize_operator)
    meta = effect['manifest']
    if meta.get('provider')=='gitlab':
        from .gitlab_drafts import reconcile as gitlab_reconcile
        try:
            return gitlab_reconcile(db,meta,effect['operation_id'],authorize,draft)
        except Exception:
            raise ValueError('GitLab state unavailable.') from None

    permissions = {'contents': 'read'}
    if draft:
        permissions['pull_requests'] = 'read'
    client = GitHubReads(config.repository, authorize, permissions)
    ref = client.get('git/ref/heads/' + quote(meta['branch'], safe='/'))
    if (not isinstance(ref, dict) or ref.get('ref') != 'refs/heads/' + meta['branch']
            or not isinstance(ref.get('object'), dict) or ref['object'].get('type') != 'commit'
            or ref['object'].get('sha') != meta['head']):
        raise ValueError('Divergent remote branch.')
    if draft:
        rows, partial = client.pages('pulls', maximum=1, params={
            'state': 'all', 'head': config.repository.split('/')[0] + ':' + meta['branch'], 'base': config.ref})
        if partial or len(rows) != 1:
            raise ValueError('No unique remote draft.')
        authorize()
        workspace_effects.confirm_draft(db, effect['operation_id'], rows[0])
        return 'DRAFT_CONFIRMED'
    authorize()
    workspace_effects.confirm_push(db, effect['operation_id'])
    return 'PUSH_CONFIRMED'

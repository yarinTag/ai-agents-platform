"""Opt-in GitLab project snapshots for workflow-owned source directories."""
import hashlib
import json
import os

from governance.enforcement import require_capability
from .git_submodules import checked_links
from .gitlab_checkout_profiles import checkout_targets
from .gitlab_read import GitLabProjectTransport
from .gitlab_read_contracts import GitLabReadError
from .gitlab_snapshot import read_snapshot_parts
from .repo_workspace import CLONE_OPERATION, SCRIPT_OPERATION, _tool
from .tool_definitions import ToolAccessError
from .tool_scopes import agent_tool_allowed, connector_authorized, execution_context, require_initiator
from workflows.git_clone_config import safe_path


def authorize_gitlab_checkout(db, execution_id, step, source):
    execution = db.get_workflow_execution(execution_id)
    workflow = db.get_workflow(execution.workflow_id) if execution else None
    agent = db.get_agent(step.agent_id)
    if (not workflow or not workflow.department_id or not workflow.organization_id or not agent
            or execution.trigger_type == 'PLAYGROUND' or agent.organization_id != workflow.organization_id
            or agent.department_id not in (None, workflow.department_id)):
        raise ToolAccessError('GitLab checkout requires a scoped workflow and agent.')
    context = execution_context(db, execution_id)
    if not context or context.get('workflow_revision') != workflow.revision or not context.get('governance'):
        raise ToolAccessError('GitLab checkout requires the saved execution policy.')
    org, department = workflow.organization_id, workflow.department_id
    require_initiator(db, context.get('initiator_id'), org, department)
    connector = connector_authorized(db, source.connector_id, org, department, agent)
    if connector.provider.lower() != 'gitlab':
        raise ToolAccessError('GitLab checkout requires a GitLab connector.')
    target = checkout_targets(connector).get(source.repository)
    if target is None or target.project_id != source.project_id:
        raise ToolAccessError('The exact GitLab project is not configured for this connector.')
    operations = (CLONE_OPERATION, SCRIPT_OPERATION) if step.type == 'script.run' else (CLONE_OPERATION,)
    for operation in operations:
        if not agent_tool_allowed(db, agent, connector, _tool(db, connector, operation)):
            raise ToolAccessError('The execution agent does not have GitLab source access.')
        require_capability(db, execution_id, agent, connector, operation, source.repository, branch=source.ref)
    return target


class _WorkflowGitLabRead(GitLabProjectTransport):
    def __init__(self, target, ref, current, *, allow_gitlinks=False):
        self._target = target
        self._ref = ref
        self._current = current
        self._commit = None
        self._allow_gitlinks = allow_gitlinks
        self.allowed_blobs = frozenset()
        super().__init__(target.connection, target.project_id, lambda: current().token)

    def _tree_page(self, body, headers, page):
        from .gitlab_snapshot_contracts import decode_tree_page
        return decode_tree_page(body, headers, page, allow_gitlinks=self._allow_gitlinks)

    def resolve_ref(self, ref):
        result = self._resolve(ref)
        if self._commit is not None and self._commit != result['commit_sha']:
            raise GitLabReadError('GITLAB_COMMIT_IDENTITY_MISMATCH')
        self._commit = result['commit_sha']
        return result

    def _authorize(self, operation, subject):
        commit = self._commit
        if (operation, subject) not in (('project_metadata', str(self._target.project_id)), ('resolve_ref', self._ref)):
            if (not commit or not isinstance(subject, str) or
                    (operation == 'repository_snapshot' and subject != commit) or
                    (operation not in ('repository_snapshot', 'repository_tree', 'read_blob')) or
                    (operation in ('repository_tree', 'read_blob') and not subject.startswith(commit + ':')) or
                    (operation == 'read_blob' and subject.split(':', 1)[1] not in self.allowed_blobs)):
                raise GitLabReadError('GITLAB_READ_OUTSIDE_SCOPE')
        if self.project_id != self._target.project_id or self.connection != self._target.connection:
            raise GitLabReadError('GITLAB_READ_OUTSIDE_SCOPE')
        self._current()


def _selected_content(nodes, roots, bindings):
    selected = tuple(node for node in nodes if node.kind != 'tree' and node.path != '.gitmodules' and (
        not roots or any(node.path == root or node.path.startswith(root + '/') for root in roots)))
    if (not selected or any(not safe_path(node.path) for node in selected)
            or any(not any(node.path == root or node.path.startswith(root + '/') for node in selected)
                   for root in roots)):
        raise ToolAccessError('GitLab snapshot contains invalid or missing selected paths.')
    links = checked_links({node.path: node.oid for node in selected if node.kind == 'commit'}, bindings)
    return tuple(node for node in selected if node.kind == 'blob'), links


def stage_gitlab_checkout(db, execution_id, step, source, directory, require_active, pin):
    target = authorize_gitlab_checkout(db, execution_id, step, source)
    provenance = hashlib.sha256(json.dumps({
        'connector': source.connector_id, 'project': target.project_id, 'origin': target.connection.server,
        'ca': target.connection.ca_pem,
    }, sort_keys=True).encode()).hexdigest()
    if pin is not None and 'source_sha256' in pin and provenance != pin['source_sha256']:
        raise ToolAccessError('GitLab project origin or CA differs from the producing checkout.')
    ref = pin['commit'] if pin is not None else source.ref

    def current():
        require_active()
        observed = authorize_gitlab_checkout(db, execution_id, step, source)
        if observed != target:
            raise ToolAccessError('GitLab checkout credentials or authority changed.')
        return observed

    try:
        with _WorkflowGitLabRead(target, ref, current, allow_gitlinks=source.submodules) as client:
            if client.project()['path_with_namespace'] != target.repository:
                raise GitLabReadError('GITLAB_PROJECT_IDENTITY_MISMATCH')

            links = {}

            def select(nodes):
                selected, pinned_links = _selected_content(nodes, source.sparse_paths, source.submodule_paths)
                links.update(pinned_links)
                client.allowed_blobs = frozenset(node.oid for node in selected)
                return selected

            cache_scope = None
            if os.environ.get('PLATFORM_GITLAB_BLOB_CACHE')=='1':
                workflow = db.get_workflow(db.get_workflow_execution(execution_id).workflow_id)
                cache_scope = (workflow.organization_id,source.connector_id,target.project_id,
                               target.connection.server,hashlib.sha256(target.connection.ca_pem.encode()).hexdigest())
            commit, _, files = read_snapshot_parts(client, ref, select=select,cache_scope=cache_scope)
    except GitLabReadError as error:
        raise ToolAccessError(str(error)) from None
    current()
    directory.mkdir(mode=0o700, exist_ok=False)
    for item in files:
        path = directory / item.path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(item.content)
        path.chmod(0o700 if item.mode == '100755' else 0o600)
    current()
    receipt = {'repository': source.repository, 'ref': source.ref, 'branch': None, 'commit': commit,
               'provider': 'gitlab', 'project_id': target.project_id, 'source_sha256': provenance}
    if links:
        receipt['submodules'] = links
    return receipt

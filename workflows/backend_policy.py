"""Workflow backend inheritance and admission, separate from model selection."""
import json
from runtime.execution_backends import parse_backend, require_backend
from .settings import validate_settings


def step_backend(settings, step):
    """Explicit step override wins; omitted/null overrides inherit workflow settings."""
    if not isinstance(step.params, dict):
        raise ValueError('Workflow step params must be an object.')
    value = step.params.get('execution_backend')
    return parse_backend(settings.execution_backend if value is None else value)


def reject_legacy_runner_dispatch(workflow):
    """No RabbitMQ publication of pilot input, even before the engine preflight."""
    from .parser import WorkflowParser
    from .git_clone_config import clone_configuration
    from .script_config import script_configuration
    try:
        definition = WorkflowParser.from_json(workflow.definition_json)
    except ValueError:
        definition = WorkflowParser.from_yaml(workflow.definition_json)
    settings = validate_settings(definition.settings)
    for step in definition.steps:
        if step_backend(settings, step).value != 'sandbox_runner':
            continue
        if (clone_configuration(step) or script_configuration(step)
                or any(step.params.get(k) is not None for k in ('channel_action','human_approval','dag_approval'))):
            continue
        raise ValueError('Sandbox Runner requires the installed PostgreSQL pilot queue.')


def validate_step_backends(definition):
    """Authoring accepts known pending backends; execution admission is separate."""
    settings = validate_settings(definition.settings)
    for step in definition.steps:
        step_backend(settings, step)


def preflight_backends(definition, *, playground=False, db=None, workflow=None, shared_enabled=False):
    """Check every AI step before any model/tool/notification side effect."""
    from .shared_workspace import preflight_shared_workspace
    from .script_config import script_configuration
    from .git_clone_config import clone_configuration
    from .agent_session_config import session_configuration, sessions_enabled
    preflight_shared_workspace(definition, playground=playground, enabled=shared_enabled)
    settings = validate_settings(definition.settings)
    from .parser import workflow_domain_id
    from storage.agent_domains import get_domain
    for step in definition.steps:
        domain_id = workflow_domain_id(step)
        if domain_id:
            if playground or db is None or workflow is None:
                raise ValueError('Agent domains require a scoped workflow outside Playground.')
            with db._get_connection() as conn:
                try:
                    domain = get_domain(conn, org_id=workflow.organization_id,
                                        dept_id=workflow.department_id, domain_id=domain_id)
                except LookupError:
                    raise ValueError('Agent domain unavailable in this department.') from None
                if (domain['agent_id'] != step.agent_id or domain['project_id'] is not None
                        or domain['status'] != 'ACTIVE' or domain['quarantined_versions']
                        or not conn.execute('SELECT 1 FROM agents WHERE id=? AND organization_id=? AND department_id=?',
                                            (step.agent_id, workflow.organization_id, workflow.department_id)).fetchone()):
                    raise ValueError('Agent domain is unavailable for this workflow step.')
        if clone_configuration(step):
            if playground:
                raise ValueError('git.clone is unavailable in Playground.')
            continue
        selected = step_backend(settings, step)
        if session_configuration(step):
            if (playground or definition.shared_workspace is not None or not sessions_enabled()
                    or selected.value not in ('direct_api', 'claude_code')):
                raise ValueError('agent.session requires enabled interactive Direct API or Claude Hosted with independent workflow steps.')
            require_backend(selected)
            if selected.value == 'claude_code':
                from runtime.claude_hosted.session_checkpoint import required_checkpoint_root
                from runtime.claude_hosted.workflow_session_policy import preflight_workflow_session
                required_checkpoint_root()
                if db is not None and workflow is not None:
                    preflight_workflow_session(db, workflow, step, settings, definition)
            continue
        if script := script_configuration(step):
            if playground:
                raise ValueError('script.run is unavailable in Playground.')
            from .repo_sandbox import sandbox_image
            sandbox_image()
            if script.dependency_cache:
                from integrations.repo_deps_cache import deployment_key
                deployment_key()
            continue
        approval = step.params.get('human_approval') is not None or step.params.get('dag_approval') is not None
        shared = step.params.get('shared_workspace')
        if shared:
            role = shared['role']
            if role == 'publish':
                continue
            if role == 'verify' and shared.get('command'):
                from .repo_sandbox import sandbox_image
                sandbox_image()
                continue
            if selected.value == 'direct_api':
                require_backend(selected)
                from .repo_sandbox import sandbox_image
                from runtime.claude_hosted.policy import read_tools
                from runtime.claude_hosted.shared_policy import validate_shared_role
                sandbox_image()
                validate_shared_role(step, settings, role)
                if db is not None and workflow is not None:
                    agent = db.get_agent(step.agent_id)
                    if not agent or agent.organization_id != workflow.organization_id or db.list_workflow_secrets(workflow.id):
                        raise ValueError('Shared Direct API requires a scoped agent and no mounted workflow secrets.')
                    read_tools(agent, editing=role == 'edit')
                continue
            if selected.value != 'claude_code':
                raise ValueError('Shared edit/verify requires a registered backend adapter for the selected runtime.')
            from runtime.claude_hosted.policy import preflight_hosted
            from runtime.claude_hosted.shared_policy import validate_shared_role
            require_backend(selected)
            validate_shared_role(step, settings, role)
            if db is not None and workflow is not None:
                preflight_hosted(db, workflow, step, settings, editing=role == 'edit')
            continue
        if playground and approval:
            raise ValueError('Human approval and merging are unavailable in Playground.')
        if step.params.get('channel_action') is not None or approval:
            continue  # Deterministic server delivery does not start an agent runtime.
        try:
            require_backend(selected, playground=playground,
                            governed_connectors=bool(step.mcp_servers))
            if selected.value == 'sandbox_runner':
                from .runner_admission import preflight_runner_step
                preflight_runner_step(definition, step, settings)
                if db is not None:
                    raise ValueError('Sandbox Runner requires the installed PostgreSQL pilot queue.')
            if selected.value == 'claude_code':
                from runtime.claude_hosted.policy import connector_only_step, require_read_workspace
                if not connector_only_step(step, settings):
                    require_read_workspace(step, settings)
                if db is not None and workflow is not None:
                    from runtime.claude_hosted.policy import preflight_hosted
                    preflight_hosted(db, workflow, step, settings)
        except ValueError as exc:
            raise ValueError(f'Workflow step {step.key}: {exc}') from None


def backend_for_task(db, task_id):
    """Resolve only persisted task lineage, never a client-supplied workflow ID."""
    if not task_id.startswith(('wf_task_', 'pg_task_', 'review_')):
        return parse_backend()
    with db._get_connection() as conn:
        row = conn.execute('SELECT e.workflow_id,s.step_key FROM workflow_step_runs s '
                           'JOIN workflow_executions e ON e.id=s.execution_id '
                           'WHERE s.task_run_id=?', (task_id,)).fetchone()
    if not row:
        # Reviews inherit their parent's backend; standalone non-workflow reviews
        # retain direct API. Missing workflow step identity is never an escape.
        if task_id.startswith('review_'):
            run = db.get_task_run(task_id)
            if run and run.parent_task_id and run.parent_task_id.startswith(('wf_task_', 'pg_task_')):
                return backend_for_task(db, run.parent_task_id)
            return parse_backend()
        raise ValueError('Workflow backend context is missing for this task.')
    workflow = db.get_workflow(row['workflow_id'])
    if not workflow:
        raise ValueError('Workflow backend definition no longer exists.')
    from .parser import WorkflowParser
    definition = WorkflowParser.from_dict(json.loads(workflow.definition_json))
    step = next((item for item in definition.steps if item.key == row['step_key']), None)
    if not step:
        raise ValueError('Workflow backend step no longer exists.')
    if step.type == 'script.run':
        raise ValueError('Script steps dispatch exclusively through the repository sandbox.')
    return step_backend(validate_settings(definition.settings), step)

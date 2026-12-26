"""Server-owned workflow tool scopes. No prompt/model argument can supply identity."""
import hashlib
import json
from datetime import datetime, timedelta
from .tool_definitions import OPERATIONS, ToolAccessError, ensure_tools, require_credentials, resource_values, target_fields, valid_channel, valid_repository


def require_initiator(db, user_id, organization_id, department_id):
    if not user_id:  # Explicit scheduled/webhook service execution, still tenant/department scoped.
        return
    user = db.get_user(user_id)
    if not user or user.status != 'ACTIVE' or user.organization_id != organization_id:
        raise ToolAccessError('The workflow initiator is no longer authorized.')
    if user.role != 'ORG_ADMIN' and (user.role not in ('MANAGER', 'OPERATOR') or not any(m['department_id'] == department_id and
            m['organization_id'] == organization_id and m['department_role'] in ('MANAGER', 'OPERATOR')
            for m in db.get_user_departments(user_id))):
        raise ToolAccessError('The workflow initiator no longer has execution access to this department.')


def connector_authorized(db, connector_id, organization_id, department_id, agent):
    connector = db.get_mcp_connector(connector_id)
    if not connector or connector.organization_id != organization_id or connector.status != 'CONNECTED':
        raise ToolAccessError('The workflow connector is unavailable in this organization.')
    grant = db.get_department_mcp_access(department_id, connector_id)
    if not grant or not grant.is_active or grant.organization_id not in (None, organization_id):
        raise ToolAccessError('The department has no active grant for this connector.')
    return connector


def agent_tool_allowed(db, agent, connector, tool):
    """Explicit agent restrictions intersect workflow/department grants; skip flags never bypass them."""
    config = agent.mcp_permissions or []
    rows = db.get_agent_mcp_permissions(agent.id)
    if not config and not rows:
        return True  # The explicit governed workflow step delegates only its declared scope.
    identifiers = (connector.id.casefold(), connector.provider.casefold())
    allowed = {'*', 'all'}
    for identifier in identifiers:
        allowed.update((identifier, identifier + '.*', identifier + '.' + tool.name.casefold()))
    if any(isinstance(value, str) and value.casefold() in allowed for value in config):
        return True
    return any(row['connector_id'] == connector.id and row.get('tool_id') in (None, tool.id, tool.name) for row in rows)


def prepare_scope(db, task_id, execution_id, step, initiator_id=None, persist=True,
                  pull_numbers=None, pull_author=None, *, approval_check=None):
    """Freeze the step's declared upper bound before launching its model process."""
    from workflows.pr_write_approval import write_configuration
    exact_write = write_configuration(step)
    if persist and exact_write:
        if approval_check is None:
            raise ToolAccessError('Exact PR write scope requires the server approval check.')
        approval_check()
    context = execution_context(db, execution_id)
    if context and context.get('read_context_only') is True and not step.mcp_servers:
        return  # Personal context binding does not enable connector/model-only mode.
    if not context and not step.mcp_servers:
        return
    execution = db.get_workflow_execution(execution_id)
    workflow = db.get_workflow(execution.workflow_id) if execution else None
    agent = db.get_agent(step.agent_id)
    if not workflow or not workflow.organization_id or not workflow.department_id or not agent:
        raise ToolAccessError('Connector execution requires an organization, department and configured agent.')
    if execution.trigger_type == 'PLAYGROUND':
        raise ToolAccessError('Playground cannot receive connector tools.')
    if not context:
        raise ToolAccessError('Workflow connector execution context is missing.')
    initiator_id = context.get('initiator_id')
    if agent.organization_id != workflow.organization_id or agent.department_id not in (None, workflow.department_id):
        raise ToolAccessError('Execution agent is outside this workflow department.')
    require_initiator(db, initiator_id, workflow.organization_id, workflow.department_id)
    references = step.params.get('authorized_resources') if isinstance(step.params, dict) else None
    if references is not None and (not isinstance(references, list) or any(not isinstance(r, dict) for r in references)):
        raise ToolAccessError('Invalid declared workflow resource scope.')
    if any(r.get('connector_id') not in step.mcp_servers for r in references or []):
        raise ToolAccessError('Resource reference is outside the step connector scope.')
    entries = []
    identifiers = set(step.mcp_servers)
    if references is not None:
        # Older builders copied every allowed connector into every step. Explicit
        # resource references narrow that superset; they never authorize extra sends.
        identifiers.intersection_update(r.get('connector_id') for r in references)
    for identifier in sorted(identifiers):
        connector = connector_authorized(db, identifier, workflow.organization_id, workflow.department_id, agent)
        provider = connector.provider.lower()
        if provider not in OPERATIONS:
            raise ToolAccessError(f'Connector provider {provider} has no governed runtime implementation.')
        profile = None
        if provider == 'mcp':
            from .mcp_profiles import load_profile
            profile = load_profile(connector)
        else:
            require_credentials(connector)
        existing = ensure_tools(db, connector)
        config = connector.configuration or {}
        group, field = target_fields(provider)
        permitted = set(profile.resources if profile else resource_values(config, group))
        refs = [r for r in references or [] if r.get('connector_id') == identifier]
        if profile and (not refs or any(set(r) != {'connector_id', 'resource_id', 'tool_name'} or
                                       r['tool_name'] != 'read_resource' or not isinstance(r['resource_id'], str) for r in refs)):
            raise ToolAccessError('MCP steps require explicit read_resource references for their profile bindings.')
        selected = {r[field] for r in refs if r.get(field)} if references is not None else permitted
        if not selected or not selected <= permitted:
            raise ToolAccessError(f'No explicit authorized {group} are configured for connector {identifier}.')
        if not profile and any(not (valid_repository(value) if provider == 'github' else valid_channel(provider, value)) for value in selected):
            raise ToolAccessError('Use exact owner/repo names and real channel IDs; display-name aliases are not executable targets.')
        requested = {r['tool_name'] for r in refs if r.get('tool_name')}
        legacy = step.params.get('tools') or step.params.get('mcp_tools') or []
        if legacy:
            requested.update([legacy] if isinstance(legacy, str) else legacy)
        if requested - set(existing):
            raise ToolAccessError('The step requests a connector tool that has no runtime implementation.')
        available = []
        for operation, tool in existing.items():
            from .tool_definitions import WRITE_OPERATIONS
            if provider == 'github' and operation in WRITE_OPERATIONS and operation not in requested:
                continue  # Legacy resource-only steps do not acquire newly added writes.
            if requested and operation not in requested:
                continue
            if not db.check_department_mcp_permission(workflow.department_id, identifier, operation)['allowed']:
                continue
            if not agent_tool_allowed(db, agent, connector, tool):
                continue
            operation_selected = ({r[field] for r in refs if r.get(field) and r.get('tool_name') in (None, operation)}
                                  if references is not None else selected)
            if not operation_selected:
                continue
            from governance.enforcement import require_capability
            try:
                for resource in operation_selected:
                    require_capability(db, execution_id, agent, connector, operation, resource,
                                       approval_path=bool(exact_write and operation == exact_write.intent.operation))
            except ToolAccessError:
                continue
            suffix = hashlib.sha256(f'{identifier}:{operation}'.encode()).hexdigest()[:24]
            entry = {'name': operation + '_' + suffix, 'operation': operation, 'tool_id': tool.id,
                'connector_id': identifier, 'provider': provider,
                'required_operation': bool(requested),
                'repositories': sorted(operation_selected) if provider == 'github' else [],
                'channels': sorted(operation_selected) if group == 'channels' else []}
            if profile:
                entry.update(resources=sorted(operation_selected), profile_fingerprint=profile.fingerprint())
            available.append(entry)
        if not available or requested - {e['operation'] for e in available}:
            raise ToolAccessError('Required connector tools are not granted to this department. Update the tool whitelist before execution.')
        entries.extend(available)
    scope = {'organization_id': workflow.organization_id, 'department_id': workflow.department_id,
        'agent_id': agent.id, 'workflow_id': workflow.id, 'initiator_id': initiator_id, 'entries': entries,
        'deadline_at': (datetime.now() + timedelta(seconds=min(step.timeout_seconds or 180, 300))).isoformat()}
    if exact_write:
        scope['exact_pr_write'] = exact_write.fingerprint(step.key)
    if not persist:
        return scope
    if pull_numbers is not None:
        scope['pull_numbers'] = pull_numbers
        scope['pull_author'] = pull_author
    with db._get_connection() as conn:
        conn.execute('INSERT INTO workflow_tool_scopes(task_id, execution_id, scope_json) VALUES (?, ?, ?)',
                     (task_id, execution_id, json.dumps(scope)))


def load_scope(db, task_id):
    with db._get_connection() as conn:
        row = conn.execute('SELECT execution_id,scope_json FROM workflow_tool_scopes WHERE task_id=?', (task_id,)).fetchone()
    if not row:
        return None
    value = json.loads(row['scope_json'])
    value['execution_id'] = row['execution_id']
    return value


def live_scope(db, task_id, frozen):
    task = db.get_task_run(task_id)
    execution = db.get_workflow_execution(frozen['execution_id'])
    workflow = db.get_workflow(frozen['workflow_id'])
    agent = db.get_agent(frozen['agent_id'])
    state = str(getattr(task.status, 'value', task.status)).lower() if task else ''
    if (state != 'running' or not execution or execution.status != 'RUNNING' or execution.trigger_type == 'PLAYGROUND'
            or frozen['deadline_at'] <= datetime.now().isoformat()):
        raise ToolAccessError('Connector scope is expired, cancelled or no longer running.')
    organization_id, department_id = frozen['organization_id'], frozen['department_id']
    if (not workflow or workflow.organization_id != organization_id or workflow.department_id != department_id
            or execution.workflow_id != workflow.id or execution.department_id != department_id
            or not agent or agent.organization_id != organization_id or agent.department_id not in (None, department_id)
            or task.agent_id != agent.id or task.organization_id != organization_id):
        raise ToolAccessError('Workflow tool identity or tenant scope changed.')
    require_initiator(db, frozen.get('initiator_id'), organization_id, department_id)
    budget = db.check_department_budget(department_id)
    if not budget.get('allowed'):
        raise ToolAccessError('Department budget does not permit further connector calls.')
    return agent


def execution_context(db, execution_id):
    with db._get_connection() as conn:
        row = conn.execute('SELECT context_json FROM workflow_execution_tool_contexts WHERE execution_id=?', (execution_id,)).fetchone()
    return json.loads(row['context_json']) if row else None


def prepare_execution_context(db, execution, workflow, definition, user_context=None):
    from workflows.git_clone_config import clone_configuration
    from workflows.script_config import checkout_input
    raw_rubric = (definition.settings or {}).get('online_evaluation')
    if raw_rubric is not None and execution.trigger_type != 'PLAYGROUND':
        from storage.workflow_online_evaluations import bind_run_revision
        from workflows.evaluation_rubric import EvaluationRubric
        bind_run_revision(db, execution, workflow, EvaluationRubric.model_validate(raw_rubric),
                          initiator_id=(user_context or {}).get('sub'))
    binding = definition.metadata.get('channel_binding') if definition.metadata else None
    workspaces = any((s.params or {}).get('workspace') is not None or clone_configuration(s) for s in definition.steps)
    shared = definition.shared_workspace is not None
    interactive = any(((s.params or {}).get('dag_approval') or {}).get('channel_binding_id') for s in definition.steps)
    live = bool(binding or workspaces or shared or interactive or definition.mcp_servers or any(s.mcp_servers for s in definition.steps))
    personal_read = bool((user_context or {}).get('sub') and workflow.organization_id and workflow.department_id)
    if not live and not personal_read:
        return
    if execution.trigger_type == 'PLAYGROUND':
        raise ToolAccessError('Playground cannot receive live connector context.')
    if not workflow.organization_id or not workflow.department_id:
        raise ToolAccessError('Live integrations require an organization and department.')
    identity = (user_context or {}).get('sub')
    # API-key/dev service callers are org-bound but have no user; they run as service executions.
    if user_context and not identity and not user_context.get('service'):
        raise ToolAccessError('Authenticated workflow initiator identity is missing.')
    require_initiator(db, identity, workflow.organization_id, workflow.department_id)
    from governance.store import capture
    context = {'governance': capture(db, workflow.organization_id, workflow.department_id),
               'workflow_revision': workflow.revision, 'organization_id': workflow.organization_id, 'department_id': workflow.department_id,
               'initiator_id': identity, 'binding': binding,
               'read_context_only': not live,
               'notification_agent_id': definition.steps[0].agent_id if definition.steps else None}
    with db._get_connection() as conn:
        conn.execute('INSERT INTO workflow_execution_tool_contexts(execution_id,context_json) VALUES (?,?)',
                     (execution.id, json.dumps(context)))
    if not live:
        return
    if shared:
        from .repo_workspace import RepositoryWorkspace, authorize_workspace
        target = definition.shared_workspace.model_dump(exclude={'version'})
        for step in definition.steps:
            role = (step.params.get('shared_workspace') or {}).get('role')
            if role:
                config = RepositoryWorkspace(**target, mode='write' if role == 'publish' else 'read')
                authorize_workspace(db, execution.id, step, config, approval_preflight=(
                    role == 'publish' and bool(step.params['shared_workspace'].get('approval_step'))
                ))
    if binding and binding.get('notify_mode', 'ON_COMPLETE') != 'NONE':
        from .notification_guard import notification_target
        try:
            notification_target(db, workflow, execution.id)
        except ToolAccessError as error:
            record_notification_error(db, execution.id, str(error))
    from workflows.human_approval import preflight as approval_preflight
    approval_preflight(db, execution, workflow, definition)
    from .repo_workspace import authorize_workspace, workspace_configuration
    from workflows.channel_action import action_configuration
    from workflows.approval_config import approval_configuration
    from .git_clone_step import authorize_sources
    steps = {step.key: step for step in definition.steps}
    for step in definition.steps:
        if checkout := clone_configuration(step):
            authorize_sources(db, execution.id, step, checkout)
            continue
        if step.type == 'script.run' and (source := checkout_input(step)):
            authorize_sources(db, execution.id, step, clone_configuration(steps[source.step]))
            continue
        channel_action = action_configuration(step)  # Validate later deliveries before any side effects.
        if step.params.get('shared_workspace'):
            continue  # The run controller independently authorizes each exact role and bound revision.
        gate = approval_configuration(step)
        if gate and gate.kind == 'pull_requests' and steps[gate.source_step].params.get('open_pr_source'):
            continue
        scope = prepare_scope(db, None, execution.id, step, persist=False)
        if scope and step.mcp_servers and not channel_action and not step.params.get('pr_write_approval'):
            from workflows.backend_policy import step_backend
            from workflows.settings import settings_for_workflow
            if step_backend(settings_for_workflow(workflow), step).value == 'claude_code':
                from .tool_definitions import operation_effect
                if not scope['entries'] or any(operation_effect(entry['provider'], entry['operation']) != 'read'
                                               for entry in scope['entries']):
                    raise ToolAccessError('Hosted connector tasks require a non-empty read-only inventory.')
        workspace = workspace_configuration(step)
        if workspace is not None:
            authorize_workspace(db, execution.id, step, workspace)  # Fail before any step runs.
            from workflows.repo_sandbox import sandbox_image
            if getattr(step, 'type', None) == 'script.run':
                sandbox_image()
                continue
            from workflows.backend_policy import step_backend
            from workflows.settings import settings_for_workflow
            if step_backend(settings_for_workflow(workflow), step).value == 'claude_code':
                from runtime.claude_hosted.policy import configured_image
                configured_image()
                if db.list_workflow_secrets(workflow.id):
                    raise ToolAccessError('Hosted SDK read-only steps do not accept workflow secrets.')
            else:
                sandbox_image()  # Validate static sandbox configuration before start notifications.
            from workflows.settings import settings_for_workflow
            if settings_for_workflow(workflow).network_allowlist:
                from workflows.repo_sandbox import proxy_image
                proxy_image()


def record_notification_error(db, execution_id, error):
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT context_json FROM workflow_execution_tool_contexts WHERE execution_id=?', (execution_id,)).fetchone()
        if row:
            context = json.loads(row['context_json'])
            context['notification_error'] = error[:1000]
            conn.execute('UPDATE workflow_execution_tool_contexts SET context_json=? WHERE execution_id=?',
                (json.dumps(context), execution_id))

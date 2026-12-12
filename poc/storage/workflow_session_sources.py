"""Resolve the current exact Slack thread or GitHub PR source on the session cursor."""
import json
from datetime import datetime, timezone

from integrations.channel_providers import CHANNEL_PROVIDERS
from integrations.identity_proofs import InvalidProof
from workflows.channel_trigger_dispatch import _rank
from .external_identities import connector_settings, resolve_user


class SessionConflict(ValueError):
    """The session or its execution no longer has the expected authority."""


def _slack(connection, organization_id, department_id, binding_id):
    row = connection.execute("""SELECT b.*,c.configuration FROM channel_bindings b
        JOIN mcp_connectors c ON c.id=b.connector_id AND c.organization_id=b.organization_id
        JOIN department_mcp_access g ON g.connector_id=b.connector_id AND g.department_id=b.department_id
        WHERE b.id=? AND b.organization_id=? AND b.department_id=? AND b.provider='slack'
        AND b.trigger_workflows=1 AND lower(c.provider)='slack' AND c.status='CONNECTED'
        AND g.is_active=1 AND (g.organization_id IS NULL OR g.organization_id=b.organization_id)""",
        (binding_id, organization_id, department_id)).fetchone()
    if row and row['channel_id'] in CHANNEL_PROVIDERS['slack'].configured_ids(json.loads(row['configuration'] or '{}')):
        return row
    return None


def _github_grant(connection, organization_id, department_id, connector_id):
    return connection.execute("""SELECT 1 FROM department_mcp_access g
        JOIN departments d ON d.id=g.department_id AND d.organization_id=?
        WHERE g.department_id=? AND g.connector_id=? AND g.is_active=1
        AND (g.organization_id IS NULL OR g.organization_id=d.organization_id)
        AND EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(g.allowed_tools) THEN
              CASE WHEN json_type(g.allowed_tools)='array' THEN g.allowed_tools ELSE '[]' END
              ELSE '[]' END) AS tool WHERE tool.value='get_pull_request')""",
        (organization_id, department_id, connector_id)).fetchone()


def _source(connection, organization_id, department_id, provider, binding_id, channel_id, thread_id):
    if provider == 'slack':
        binding = _slack(connection, organization_id, department_id, binding_id)
        if not binding or channel_id not in (None, binding['channel_id']):
            return None
        connector_id, channel_id, revision = binding['connector_id'], binding['channel_id'], binding['revision']
    else:
        connector_id, revision = binding_id, 0
        if not _github_grant(connection, organization_id, department_id, connector_id):
            return None
    try:
        _, actual, (_, account, scope), version = connector_settings(connection, connector_id, organization_id)
    except InvalidProof:
        return None
    if actual != provider:
        return None
    if provider == 'github':
        repositories, proof_repo, proof_pr = scope
        if channel_id not in repositories or (channel_id, thread_id) == (proof_repo, proof_pr):
            return None
    return {'binding_id': binding_id, 'binding_revision': revision, 'connector_id': connector_id,
            'channel_id': channel_id, 'thread_id': thread_id, 'provider': provider, 'account': account,
            'credential_version': version}


def source_current(connection, row):
    current = _source(connection, row['organization_id'], row['department_id'], row['provider'],
                      row['binding_id'], row['channel_id'], row['thread_id'])
    return (current is not None and all(row[key] == value for key, value in current.items())
            and (row['provider'] != 'github' or _github_policy(connection, row)))


def _github_policy(connection, source):
    from governance.models import timestamp
    from governance.policy import evaluate_policy_layer

    org, department = source['organization_id'], source['department_id']
    connector = source['connector_id']
    _, _, (_, _, (repositories, _, _)), _ = connector_settings(connection, connector, org)
    linked = connection.execute("""SELECT x.workflow_id,s.agent_id,
            json_extract(c.context_json,'$.governance') AS governance
        FROM workflow_executions x JOIN workflow_step_runs s ON s.execution_id=x.id
        JOIN workflow_execution_tool_contexts c ON c.execution_id=x.id
        WHERE x.id=? AND s.task_run_id=?""", (source['execution_id'], source['task_id'])).fetchone()
    if not linked or not linked['governance']:
        return False
    frozen = json.loads(linked['governance'])
    if (frozen.get('organization_id'), frozen.get('department_id')) != (org, department):
        return False
    context = {'capability_id': 'github.get_pull_request', 'connector_id': connector,
               'resource_type': 'repository', 'resource_id': repositories[source['channel_id']],
               'user_id': source['initiator_id'], 'agent_id': linked['agent_id'], 'workflow_id': linked['workflow_id']}
    if any(evaluate_policy_layer(item['document'], context, timestamp(frozen['captured_at'])) != 'allowed'
           for item in frozen['policies']):
        return False
    current = connection.execute("""SELECT document_json FROM capability_policies WHERE organization_id=?
        AND ((scope_type='organization' AND scope_id=?) OR (scope_type='department' AND scope_id=?))""",
        (org, org, department)).fetchall()
    now = datetime.now(timezone.utc)
    return all(evaluate_policy_layer(json.loads(item['document_json']), context, now) == 'allowed' for item in current)


def authorize_source(connection, db, workflow, config, user_id):
    if config.provider == 'slack':
        source = (config.binding_id, None, config.thread_ts)
    else:
        source = (config.connector_id, str(config.repository_id), str(config.pull_number))
    org, department = workflow.organization_id, workflow.department_id
    identity = _source(connection, org, department, config.provider, *source)
    if not identity or not user_id or _rank(connection, org, department, user_id) < 2:
        raise SessionConflict('Interactive workflow requires an authorized user and current conversation grant.')
    connector_id = identity['connector_id']
    link = connection.execute("""SELECT subject FROM external_identity_links WHERE organization_id=?
        AND connector_id=? AND provider=? AND account=? AND user_id=?""",
        (org, connector_id, config.provider, identity['account'], user_id)).fetchone()
    if not link or resolve_user(db, org, connector_id, link['subject'], connection=connection) != user_id:
        raise SessionConflict('Interactive workflow initiator must have a current provider identity link.')
    return {**identity, 'initiator_subject': link['subject']}


def initial_source(connection, db, execution_id, task_id, *, expected_status='RUNNING'):
    """Resolve the source from the captured execution instead of runtime arguments."""
    from types import SimpleNamespace
    from workflows.agent_session_config import session_configuration
    from workflows.parser import WorkflowParser

    row = connection.execute("""SELECT w.organization_id,w.department_id,w.definition_json,s.step_key,
            json_extract(c.context_json,'$.initiator_id') AS initiator
        FROM workflow_executions x JOIN workflow_step_runs s ON s.execution_id=x.id
        JOIN task_runs t ON t.run_id=s.task_run_id AND t.agent_id=s.agent_id
        JOIN workflows w ON w.id=x.workflow_id AND w.organization_id=t.organization_id
        JOIN workflow_execution_tool_contexts c ON c.execution_id=x.id
        WHERE x.id=? AND s.task_run_id=? AND x.status=? AND x.department_id=w.department_id
        AND json_extract(c.context_json,'$.workflow_revision')=w.revision""",
        (execution_id, task_id, expected_status)).fetchone()
    if not row:
        raise SessionConflict('Interactive initial turn lacks current execution authority.')
    definition = WorkflowParser.from_json(row['definition_json'])
    step = next((step for step in definition.steps if step.key == row['step_key']), None)
    config = session_configuration(step)
    if config is None:
        raise SessionConflict('Interactive initial turn lacks a saved conversation.')
    source = authorize_source(connection, db, SimpleNamespace(**dict(row)), config, row['initiator'])
    if config.provider == 'github' and not _github_policy(connection, {**source, 'initiator_id': row['initiator'],
            'execution_id': execution_id, 'task_id': task_id, 'organization_id': row['organization_id'],
            'department_id': row['department_id']}):
        raise SessionConflict('Interactive pull request input lacks current and captured policy authority.')
    return {'initiator_id': row['initiator'], **source}

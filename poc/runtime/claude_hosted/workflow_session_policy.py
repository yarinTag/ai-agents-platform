"""Native, tool-free sessions owned by a verified interactive workflow turn."""
import hashlib
import time
from dataclasses import dataclass, replace

from runtime.direct_pricing import pricing
from storage.runtime_settings import OrganizationRuntimeSettings
from storage.workflow_agent_sessions import authorize_worker
from workflows.agent_session_config import session_configuration, sessions_enabled
from workflows.backend_policy import step_backend
from workflows.parser import WorkflowParser
from workflows.settings import validate_settings
from workflows.skill_inheritance import workflow_skill_ids
from .policy import resolve_sdk_model
from .session_checkpoint import SessionCheckpoint, required_checkpoint_root


def _configuration(db, workflow, agent, settings, definition):
    if (not agent or agent.organization_id != workflow.organization_id
            or agent.department_id not in (None, workflow.department_id)
            or agent.skills or agent.dangerously_skip_permissions):
        raise ValueError('Hosted workflow sessions require a scoped agent without skill or permission overrides.')
    if (definition.shared_workspace or settings.network_allowlist or workflow_skill_ids(definition.to_dict())
            or db.list_workflow_secrets(workflow.id)):
        raise ValueError('Hosted workflow sessions require isolated text execution without skills or secrets.')
    credentials = OrganizationRuntimeSettings(db, workflow.organization_id)
    agent = replace(agent, model=settings.model) if settings.model not in (None, 'default') else agent
    model = resolve_sdk_model(agent, credentials)
    version = credentials.credential_version('direct_anthropic')
    if version is None:
        raise ValueError('Configure an Anthropic API key for this organization.')
    return agent, credentials, {
        'credential_version': version, 'model': model, 'max_tokens': min(max(agent.max_tokens, 1), 32000),
        'instructions_sha256': hashlib.sha256((agent.system_prompt or '').encode()).hexdigest(),
    }


def preflight_workflow_session(db, workflow, step, settings, definition):
    required_checkpoint_root()
    agent = db.get_agent(step.agent_id)
    _, credentials, configuration = _configuration(db, workflow, agent, settings, definition)
    if not credentials.resolve_credential('direct_anthropic') or pricing('direct_anthropic', configuration['model'])['rates'] is None:
        raise ValueError('Hosted workflow sessions require an organization key and explicit token pricing.')


def _identity(db, task_id, execution_id):
    task = db.get_task_run(task_id)
    execution = db.get_workflow_execution(execution_id)
    workflow = db.get_workflow(execution.workflow_id) if execution else None
    if (not sessions_enabled() or not task or not workflow or not workflow.department_id
            or task.organization_id != workflow.organization_id or task.project_id or task.parent_task_id
            or task.root_task_id or getattr(task.status, 'value', task.status) != 'running'
            or db.get_task_read_contexts(task_id) or db.get_task_workflow_contexts(task_id) != [
                {'workflow_execution_id': execution_id, 'workflow_id': workflow.id}]):
        raise ValueError('The hosted interactive workflow task is no longer authorized.')
    with db._get_connection() as conn:
        links = conn.execute('''SELECT step_key FROM workflow_step_runs WHERE execution_id=? AND task_run_id=?
                                AND agent_id=? LIMIT 2''', (execution_id, task_id, task.agent_id)).fetchall()
    if len(links) != 1:
        raise ValueError('The hosted interactive task must belong to exactly one step.')
    definition = WorkflowParser.from_json(workflow.definition_json)
    step = next((item for item in definition.steps if item.key == links[0]['step_key']), None)
    settings = validate_settings(definition.settings)
    if (not step or step.agent_id != task.agent_id or not session_configuration(step)
            or step_backend(settings, step).value != 'claude_code'):
        raise ValueError('The hosted interactive step or backend changed.')
    agent, credentials, configuration = _configuration(db, workflow, db.get_agent(task.agent_id), settings, definition)
    scope = {
        'workflow_id': workflow.id, 'revision': workflow.revision, 'organization_id': workflow.organization_id,
        'department_id': workflow.department_id, 'step_key': step.key, 'agent_id': task.agent_id,
        'definition_sha256': hashlib.sha256(workflow.definition_json.encode()).hexdigest(),
    }
    return scope, configuration, step, settings, agent, credentials


@dataclass(frozen=True)
class WorkflowHostedSession:
    task_id: str
    execution_id: str
    session_id: str | None
    turn: int
    source: dict
    scope: dict
    configuration: dict
    deadline: float
    machine_size: str
    tools: tuple = ()
    connector_only: bool = False
    text_only: bool = True

    @property
    def organization_id(self):
        return self.scope['organization_id']

    @property
    def department_id(self):
        return self.scope['department_id']

    @property
    def credential_version(self):
        return self.configuration['credential_version']

    @property
    def model(self):
        return self.configuration['model']

    @property
    def max_tokens(self):
        return self.configuration['max_tokens']

    def authorize(self, db):
        if time.monotonic() >= self.deadline:
            raise ValueError('Hosted interactive workflow turn expired.')
        scope, config, _, _, _, credentials = _identity(db, self.task_id, self.execution_id)
        turn, source = authorize_worker(db, self.task_id, self.execution_id, self.session_id, hosted=True)
        if (scope, config, turn, source) != (self.scope, self.configuration, self.turn, self.source):
            raise ValueError('Hosted interactive workflow turn authority changed.')
        return None, credentials

    def checkpoint(self, image, sdk_version, cli_version):
        return SessionCheckpoint(required_checkpoint_root(), task_id=self.task_id, binding={
            'profile': 'workflow-text-v1', 'execution': self.execution_id, 'source': self.source,
            'scope': self.scope, 'configuration': self.configuration,
            'image': image, 'sdk': sdk_version, 'cli': cli_version,
        })


def workflow_session_context(db, task_id, execution_id, session_id):
    scope, config, step, settings, agent, _ = _identity(db, task_id, execution_id)
    turn, source = authorize_worker(db, task_id, execution_id, session_id, hosted=True)
    return (WorkflowHostedSession(task_id, execution_id, session_id, turn, source, scope, config,
            time.monotonic() + min(max(step.timeout_seconds, 1), 300), settings.machine_size), agent)

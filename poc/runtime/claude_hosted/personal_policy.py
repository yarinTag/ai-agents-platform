"""Tool-free hosted personal tasks, authorized from immutable HTTP admission."""
import hashlib
import time
from dataclasses import dataclass

from fastapi import HTTPException
from starlette.requests import Request

from backend.security.identity import load_actor
from backend.security.resource_access import Resources
from storage.runtime_settings import OrganizationRuntimeSettings
from .policy import resolve_sdk_model
from .session_checkpoint import SessionCheckpoint, required_checkpoint_root

NATIVE_PROVIDER = 'claude_code_native'
PERSONAL_PROFILE = 'personal-text-v1'


def _agent_policy(agent, credentials):
    if (agent.runtime_provider != NATIVE_PROVIDER or agent.skills or agent.dangerously_skip_permissions
            or agent.is_workflow_agent):
        raise ValueError('Personal hosted tasks require a native Claude agent without skill or permission overrides.')
    return (resolve_sdk_model(agent, credentials), min(max(agent.max_tokens, 1), 32000),
            hashlib.sha256((agent.system_prompt or '').encode()).hexdigest())


def _read_identity(db, task_id):
    task = db.get_task_run(task_id)
    bindings = db.get_task_read_contexts(task_id)
    if (not task or task.parent_task_id or task.root_task_id or len(bindings) != 1
            or db.get_task_workflow_contexts(task_id)):
        raise ValueError('An exact personal task admission is required for hosted execution.')
    binding = bindings[0]
    if (binding['task_id'] != task_id or not binding['initiator_id']
            or any(binding[key] != getattr(task, key) for key in ('organization_id', 'agent_id', 'project_id'))):
        raise ValueError('Hosted personal task identity changed.')
    agent = db.get_agent(task.agent_id)
    if not agent or agent.organization_id != task.organization_id:
        raise ValueError('The hosted personal agent is unavailable.')
    department_id = binding['department_id'] or agent.department_id
    if not department_id or agent.department_id not in (None, department_id):
        raise ValueError('Hosted personal tasks require a fixed department.')
    request = Request({'type': 'http', 'method': 'GET', 'path': '/runtime-context',
        'headers': [(b'x-department-id', department_id.encode())], 'query_string': b''})
    request.state.user = {'sub': binding['initiator_id'], 'org_id': binding['organization_id']}
    try:
        resources = Resources(load_actor(request, db))
        resources.require('department', department_id, 2)
        resources.require('task', task_id, 2)
    except HTTPException:
        raise ValueError('Hosted personal task access was revoked.') from None
    if not db.get_department(department_id):
        raise ValueError('Hosted personal task department is unavailable.')
    return task, agent, binding, department_id


@dataclass(frozen=True)
class PersonalHostedContext:
    task_id: str
    organization_id: str
    department_id: str
    credential_version: int
    deadline: float
    model: str
    max_tokens: int
    prompt_hash: str
    binding: dict
    tools: tuple = ()
    connector_only: bool = False
    text_only: bool = True

    @property
    def execution_id(self):
        # Ledger namespace cannot collide with a workflow execution.
        return 'hosted_personal:' + self.task_id

    def authorize(self, db):
        if time.monotonic() >= self.deadline:
            raise ValueError('Hosted personal task deadline expired.')
        task, agent, binding, department = _read_identity(db, self.task_id)
        if (department != self.department_id or binding != self.binding
                or getattr(task.status, 'value', task.status) != 'running'):
            raise ValueError('Hosted personal task is no longer authorized to run.')
        credentials = OrganizationRuntimeSettings(db, self.organization_id)
        if (credentials.credential_version('direct_anthropic') != self.credential_version
                or _agent_policy(agent, credentials) != (self.model, self.max_tokens, self.prompt_hash)):
            raise ValueError('Hosted personal model, instructions or credentials changed.')
        return None, credentials

    def checkpoint(self, image, sdk_version, cli_version):
        return SessionCheckpoint(required_checkpoint_root(), task_id=self.task_id, binding={
            'profile': PERSONAL_PROFILE, 'principal': self.binding, 'department': self.department_id,
            'key_version': self.credential_version, 'model': self.model, 'max_tokens': self.max_tokens,
            'instructions': self.prompt_hash, 'image': image, 'sdk': sdk_version, 'cli': cli_version,
        })


def personal_context(db, run, *, starting=False):
    task, agent, binding, department = _read_identity(db, run.run_id)
    credentials = OrganizationRuntimeSettings(db, task.organization_id)
    version = credentials.credential_version('direct_anthropic')
    if version is None:
        raise ValueError('Configure an Anthropic API key for this organization.')
    model, max_tokens, prompt_hash = _agent_policy(agent, credentials)
    context = PersonalHostedContext(task.run_id, task.organization_id, department, version,
                                   time.monotonic() + 900, model, max_tokens, prompt_hash, binding)
    if not starting:
        context.authorize(db)
    return context, agent

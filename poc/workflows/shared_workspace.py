"""Authoring and admission contract for an execution-owned GitHub workspace."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .backend_policy import step_backend
from .settings import validate_settings


class SharedWorkspace(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    version: Literal[1]
    connector_id: str = Field(min_length=1, max_length=200)
    repository: str = Field(min_length=3, max_length=150)
    ref: str | None = Field(default=None, min_length=1, max_length=200)


class WorkspaceStep(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    role: Literal['edit', 'verify', 'publish']
    source_step: str | None = None
    command: list[str] | None = Field(default=None, min_length=1, max_length=64)
    approval_step: str | None = Field(default=None, min_length=1, max_length=80)


def parse_shared_workspace(raw):
    from integrations.repo_workspace import validate_repository_target

    if not isinstance(raw, dict) or type(raw.get('version')) is not int:
        raise ValueError('SHARED_WORKSPACE_SCHEMA: expected an object with integer version 1.')
    try:
        config = SharedWorkspace.model_validate(raw)
        if config.connector_id.strip() != config.connector_id:
            raise ValueError('Connector ID must be exact.')
        validate_repository_target(config.repository, config.ref)
    except ValueError:
        raise ValueError('SHARED_WORKSPACE_SCHEMA: expected version 1, an exact connector and owner/repo, and an optional plain ref.') from None
    return config


def _ancestors(step_key, dependencies):
    seen = set()
    pending = list(dependencies[step_key])
    while pending:
        name = pending.pop()
        if name not in seen:
            seen.add(name)
            pending.extend(dependencies.get(name, ()))
    return seen


def validate_shared_workspace(definition):
    participating = [step for step in definition.steps if 'shared_workspace' in step.params]
    if definition.shared_workspace is None:
        if participating:
            raise ValueError('SHARED_WORKSPACE_SCHEMA: step roles require a workflow shared_workspace.')
        return
    settings = validate_settings(definition.settings)
    roles = {'edit': [], 'verify': [], 'publish': []}
    approval_key = None
    for step in definition.steps:
        if step.params.get('workspace') is not None:
            raise ValueError('SHARED_WORKSPACE_CONFLICT: legacy step workspaces cannot be mixed with shared mode.')
    for step in participating:
        try:
            use = WorkspaceStep.model_validate(step.params['shared_workspace'])
        except ValueError:
            raise ValueError('SHARED_WORKSPACE_SCHEMA: invalid step role or source_step.') from None
        if step.condition:
            raise ValueError('SHARED_WORKSPACE_DAG: required workspace roles cannot be conditional.')
        if 'command' in step.params['shared_workspace']:
            if (use.role != 'verify' or use.command is None or not use.command[0].strip()
                    or any('\0' in part or len(part) > 2048 for part in use.command)):
                raise ValueError('SHARED_WORKSPACE_SCHEMA: command requires a bounded verifier argv.')
            if 'execution_backend' in step.params:
                raise ValueError('SHARED_WORKSPACE_BACKEND: command verification is a server action.')
        if step.mcp_servers or any(step.params.get(key) is not None for key in (
            'channel_action', 'human_approval', 'dag_approval', 'required_outcome', 'reviewerAgentId'
        )):
            raise ValueError('SHARED_WORKSPACE_CONFLICT: workspace roles cannot combine with legacy execution actions.')
        if use.role == 'publish':
            approval_key = use.approval_step
            if 'execution_backend' in step.params:
                raise ValueError('SHARED_WORKSPACE_BACKEND: publish is a server action.')
        elif 'approval_step' in step.params['shared_workspace']:
            raise ValueError('SHARED_WORKSPACE_DAG: only publish can name an approval step.')
        elif use.command is None and step_backend(settings, step).value not in ('direct_api', 'claude_code'):
            raise ValueError('SHARED_WORKSPACE_BACKEND: edit/verify require direct_api or claude_code.')
        if (use.role == 'verify') != bool(use.source_step) or (
            use.role != 'verify' and 'source_step' in step.params['shared_workspace']
        ):
            raise ValueError('SHARED_WORKSPACE_DAG: only verify declares a required source_step.')
        roles[use.role].append((step.key, use.source_step))

    if len(roles['edit']) != 1 or not roles['verify'] or len(roles['publish']) != 1:
        raise ValueError('SHARED_WORKSPACE_DAG: require one edit, at least one verify and one publish.')
    edit, _ = roles['edit'][0]
    publish, _ = roles['publish'][0]
    dependencies = {step.key: step.depends_on for step in definition.steps}
    for verify, source in roles['verify']:
        if source != edit or edit not in _ancestors(verify, dependencies):
            raise ValueError('SHARED_WORKSPACE_DAG: every verifier must depend on its declared edit step.')
    if not {key for key, _ in roles['verify']} <= _ancestors(publish, dependencies):
        raise ValueError('SHARED_WORKSPACE_DAG: publish must depend on every verifier.')
    from .dag_approval_config import dag_approval_policy
    barriers = {step.key: (step, policy) for step in definition.steps if (policy := dag_approval_policy(step))}
    if approval_key is None:
        if barriers:
            raise ValueError('SHARED_WORKSPACE_DAG: a shared approval barrier must be named by publish.')
        return
    binding = barriers.get(approval_key)
    verification_keys = {key for key, _ in roles['verify']}
    if (len(barriers) != 1 or not binding or binding[1].mode != 'INDEPENDENT'
            or binding[0].condition or approval_key not in _ancestors(publish, dependencies)
            or not verification_keys <= _ancestors(approval_key, dependencies)):
        raise ValueError('SHARED_WORKSPACE_DAG: publish approval must independently follow every verifier.')


def preflight_shared_workspace(definition, *, playground=False, enabled=False):
    validate_shared_workspace(definition)
    if definition.shared_workspace is not None:
        if playground:
            raise ValueError('SHARED_WORKSPACE_PLAYGROUND: shared workspaces are unavailable in Playground.')
        if not enabled:
            raise ValueError('SHARED_WORKSPACE_UNAVAILABLE: shared workspace execution is not enabled.')

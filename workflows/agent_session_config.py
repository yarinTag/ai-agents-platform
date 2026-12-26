"""Authoring contract for an interactive workflow task bound to one thread."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
import os


def sessions_enabled():
    return os.getenv('PLATFORM_WORKFLOW_AGENT_SESSIONS') == '1'


class AgentSessionLimits(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    timeout_seconds: int = Field(default=900, ge=60, le=3600)
    max_turns: int = Field(default=12, ge=1, le=32)


class SlackSession(AgentSessionLimits):
    provider: Literal['slack'] = 'slack'
    binding_id: str = Field(pattern=r'^chb_[a-f0-9]{32}$')
    thread_ts: str = Field(pattern=r'^[0-9]{1,16}\.[0-9]{1,9}$')


class GitHubSession(AgentSessionLimits):
    provider: Literal['github']
    connector_id: str = Field(min_length=1, max_length=128)
    repository_id: int = Field(gt=0, lt=2**63)
    pull_number: int = Field(gt=0, lt=2**63)


_SESSION = TypeAdapter(SlackSession | GitHubSession)


def session_configuration(step):
    if getattr(step, 'type', None) != 'agent.session':
        return None
    params = step.params or {}
    if step.mcp_servers or set(params) - {'session', 'agentId', 'execution_backend'}:
        raise ValueError('agent.session requires a tool-free step and one bound conversation.')
    return _SESSION.validate_python(params.get('session'))

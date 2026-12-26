"""Authoring contract for deterministic scripts in governed repository sandboxes."""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_SEGMENT = re.compile(r'[A-Za-z0-9_.-]{1,100}')


class DependencyCacheConfig(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    kind: Literal['npm', 'python']
    lockfile: str | None = Field(default=None, min_length=1, max_length=240)

    @field_validator('lockfile')
    @classmethod
    def safe_lockfile(cls, value):
        from .git_clone_config import safe_path
        if value is not None and not safe_path(value):
            raise ValueError('Dependency lockfile must be an ordinary relative file.')
        return value

    @property
    def selected_lockfile(self):
        return self.lockfile or {'npm': 'package-lock.json', 'python': 'requirements.txt'}[self.kind]


class ScriptRunConfig(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    interpreter: Literal['bash', 'python']
    path: str = Field(min_length=1, max_length=240)
    args: list[str] = Field(default_factory=list, max_length=24)
    success_exit_codes: list[int] = Field(default_factory=lambda: [0], min_length=1, max_length=16)
    dependency_cache: DependencyCacheConfig | None = None

    @field_validator('path')
    @classmethod
    def repository_file(cls, value):
        if any(not _SEGMENT.fullmatch(part) or part in {'.', '..'} or part.casefold() == '.git'
               for part in value.split('/')):
            raise ValueError('Script path must identify an ordinary relative repository file.')
        return value

    @field_validator('args')
    @classmethod
    def literal_arguments(cls, values):
        if any(len(value) > 512 or '\x00' in value for value in values):
            raise ValueError('Script arguments must be bounded literal strings.')
        return values

    @field_validator('success_exit_codes')
    @classmethod
    def normal_exit_codes(cls, values):
        if len(set(values)) != len(values) or any(not 0 <= code <= 125 for code in values):
            raise ValueError('Successful script exit codes must be unique integers from 0 to 125.')
        return values


class CheckoutInput(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    step: str = Field(min_length=1, max_length=128)
    repository: str = Field(pattern=r'^[a-z][a-z0-9_-]{0,47}$')


def checkout_input(step):
    raw = (step.params or {}).get('checkout_sources')
    return CheckoutInput.model_validate(raw) if raw is not None else None


def script_configuration(step):
    params = step.params or {}
    if getattr(step, 'type', None) != 'script.run':
        return None
    if step.mcp_servers or step.skills or set(params) - {'script', 'workspace', 'checkout_sources', 'agentId'}:
        raise ValueError('script.run accepts a script and read-only workspace, without other step actions.')
    from integrations.repo_workspace import workspace_configuration
    workspace = workspace_configuration(step)
    checked = checkout_input(step)
    if (workspace is None) == (checked is None) or workspace is not None and workspace.mode != 'read':
        raise ValueError('script.run requires one read-only workspace or an exact checkout step.')
    return ScriptRunConfig.model_validate(params.get('script'))

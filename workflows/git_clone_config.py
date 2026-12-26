"""Saved workflow contract for bounded, independently governed checkouts."""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_PART = re.compile(r'[A-Za-z0-9_.@+ -]{1,120}')
_PROTECTED = {'.git', '.gitmodules'}
_DEVICE = re.compile(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', re.IGNORECASE)


def safe_path(path):
    return (len(path) <= 384 and all(_PART.fullmatch(part) and part not in {'.', '..'}
            and part.casefold() not in _PROTECTED and not part.endswith(('.', ' ')) and not _DEVICE.fullmatch(part)
            for part in path.split('/')))


def valid_gitlab_repository(name):
    return (isinstance(name, str) and '/' in name and len(name) <= 150 and safe_path(name)
            and re.fullmatch(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+', name) is not None)


class CheckoutSource(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    alias: str = Field(pattern=r'^[a-z][a-z0-9_-]{0,47}$')
    provider: Literal['github', 'gitlab'] = 'github'
    connector_id: str = Field(min_length=1, max_length=200)
    repository: str = Field(min_length=3, max_length=150)
    project_id: int | None = Field(default=None, gt=0, lt=2**63)
    ref: str | None = Field(default=None, min_length=1, max_length=200)
    depth: int = Field(default=1, ge=1, le=128)
    single_branch: bool = True
    sparse_paths: list[str] = Field(default_factory=list, max_length=32)
    submodules: bool = False
    submodule_paths: dict[str, str] = Field(default_factory=dict, max_length=7)

    @field_validator('alias')
    @classmethod
    def usable_alias(cls, alias):
        if not safe_path(alias):
            raise ValueError('Checkout alias must name an ordinary workspace directory.')
        return alias

    @field_validator('sparse_paths')
    @classmethod
    def literal_paths(cls, paths):
        if any(not safe_path(path) for path in paths) or len(set(paths)) != len(paths):
            raise ValueError('Sparse paths must be unique literal relative repository paths.')
        return paths

    @model_validator(mode='after')
    def target(self):
        if self.submodules != bool(self.submodule_paths):
            raise ValueError('Submodules require explicit path-to-source bindings.')
        paths = sorted(path.casefold() for path in self.submodule_paths)
        if (any(not safe_path(path) for path in self.submodule_paths)
                or len(set(paths)) != len(paths)
                or any(right.startswith(left + '/') for left in paths for right in paths)):
            raise ValueError('Submodule paths must be safe, nonoverlapping workspace paths.')
        if self.provider == 'github':
            from integrations.repo_workspace import validate_repository_target
            validate_repository_target(self.repository, self.ref)
            if self.project_id is not None:
                raise ValueError('GitHub checkout targets use owner/name.')
        else:
            from integrations.gitlab_read_contracts import GitLabReadError, validate_ref
            if not valid_gitlab_repository(self.repository) or self.project_id is None:
                raise ValueError('GitLab requires an exact project ID and repository namespace.')
            if not self.single_branch or self.depth != 1:
                raise ValueError('GitLab snapshots require one ref and depth 1.')
            if self.ref is not None:
                try:
                    validate_ref(self.ref)
                except GitLabReadError:
                    raise ValueError('GitLab snapshots require an explicit valid ref.') from None
        return self


class CloneConfiguration(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    repos: list[CheckoutSource] = Field(min_length=1, max_length=8)

    @field_validator('repos')
    @classmethod
    def unique_aliases(cls, sources):
        aliases = {source.alias for source in sources}
        if len(aliases) != len(sources):
            raise ValueError('Each checkout needs a unique workspace alias.')
        parents = {}
        for source in sources:
            for child in source.submodule_paths.values():
                if child not in aliases or child in parents:
                    raise ValueError('Each submodule needs its own declared repository alias.')
                parents[child] = source.alias
        for source in sources:
            seen = {source.alias}
            parent = parents.get(source.alias)
            while parent is not None:
                if parent in seen:
                    raise ValueError('Submodule bindings cannot form a cycle.')
                seen.add(parent)
                parent = parents.get(parent)
            if source.alias in parents and (source.ref is not None or not source.single_branch):
                raise ValueError('A submodule source uses only the ref from the parent commit.')
            if source.alias not in parents and source.provider == 'gitlab' and source.ref is None:
                raise ValueError('GitLab snapshots require an explicit valid ref.')
        return sources

    def submodule_parents(self):
        return {child: (source.alias, path) for source in self.repos for path, child in source.submodule_paths.items()}


def clone_configuration(step):
    if getattr(step, 'type', None) != 'git.clone':
        return None
    params = step.params or {}
    if step.mcp_servers or step.skills or set(params) - {'repos', 'agentId'}:
        raise ValueError('git.clone accepts repository targets and no other step actions.')
    return CloneConfiguration.model_validate({'repos': params.get('repos')})

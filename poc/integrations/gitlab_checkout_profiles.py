"""Deployment credentials for workflow GitLab sources, scoped by tenant and project."""
from dataclasses import dataclass, field
import json
import os
import re

from workflows.git_clone_config import valid_gitlab_repository
from .gitlab_read_contracts import GitLabConnection
from .tool_definitions import ToolAccessError, resource_values


def gitlab_checkout_enabled():
    return os.environ.get('PLATFORM_WORKFLOW_GITLAB_CHECKOUTS') == '1'


@dataclass(frozen=True)
class GitLabCheckoutTarget:
    connection: GitLabConnection
    project_id: int
    repository: str
    token: str = field(repr=False)


def checkout_targets(connector):
    if not gitlab_checkout_enabled():
        raise ToolAccessError('Workflow GitLab checkout is disabled.')
    try:
        data = json.loads(os.getenv('PLATFORM_GITLAB_CHECKOUT_PROFILES', '{}'))
        profile = data[connector.organization_id][connector.id]
        if set(profile) != {'connection', 'projects'} or not 1 <= len(profile['projects']) <= 128:
            raise ValueError()
        connection = GitLabConnection.model_validate(profile['connection'])
        configured = set(resource_values(connector.configuration or {}, 'repositories'))
        targets = {}
        for identifier, project in profile['projects'].items():
            repository, token = project['repository'], project['token']
            if (set(project) != {'repository', 'token'} or not re.fullmatch(r'[1-9][0-9]{0,18}', identifier)
                    or int(identifier) >= 2**63 or not valid_gitlab_repository(repository)
                    or repository in targets
                    or not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~-]{1,4096}', token)):
                raise ValueError()
            targets[repository] = GitLabCheckoutTarget(connection, int(identifier), repository, token)
        return {name: target for name, target in targets.items() if name in configured}
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        raise ToolAccessError('Invalid GitLab checkout deployment profile.') from None

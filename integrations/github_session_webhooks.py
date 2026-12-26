"""Authenticate GitHub App PR comment deliveries before projecting their content."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import os
import re

from .identity_proofs import InvalidProof
from .tool_definitions import resource_values, valid_repository


def positive_id(value):
    return type(value) is int and 0 < value < 2**63


def configuration(config, connector_id, organization_id):
    """Keep the signing secret in deployment configuration, scoped to a connector."""
    try:
        secrets = json.loads(os.getenv('PLATFORM_GITHUB_SESSION_SIGNING_SECRETS', '{}'))
        secret = secrets[organization_id][connector_id]
        install = config['github_installation_id']
        repositories = config['github_session_repositories']
        proof_repo = config['github_identity_repository_id']
        proof_pr = config['github_identity_pull_number']
        names = set(resource_values(config, 'repositories'))
        if (not isinstance(secret, str) or not re.fullmatch(r'[\x21-\x7e]{32,256}', secret)
                or not positive_id(install) or not positive_id(proof_repo) or not positive_id(proof_pr)
                or not isinstance(repositories, dict) or str(proof_repo) not in repositories
                or any(not re.fullmatch(r'[1-9][0-9]{0,18}', key) or not positive_id(int(key))
                       or not isinstance(name, str) or name not in names or not valid_repository(name)
                       for key, name in repositories.items())):
            raise ValueError()
        return secret, str(install), (repositories, str(proof_repo), str(proof_pr))
    except (KeyError, ValueError, TypeError):
        raise InvalidProof('PROVIDER_UNCONFIGURED') from None


@dataclass(frozen=True)
class Comment:
    repository_id: str
    pull_number: str
    comment_id: str
    sender_id: str
    text: str
    created_at: int
    challenge: str | None


def project(raw, headers, settings, now):
    secret, install, (repositories, proof_repo, proof_pr) = settings
    signature = 'sha256=' + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature.encode(), headers.get('x-hub-signature-256', '').encode()):
        raise InvalidProof('INVALID_PROOF')
    event = headers.get('x-github-event')
    if event not in ('issue_comment', 'pull_request_review_comment'):
        return None
    payload = json.loads(raw)
    if payload['action'] != 'created':
        return None
    inline = event == 'pull_request_review_comment'
    if inline:
        pull = payload['pull_request']
        pull_number, pull_url = pull['number'], pull['url']
    else:
        issue = payload['issue']
        if 'pull_request' not in issue:
            return None
        pull_number, pull_url = issue['number'], issue['pull_request']['url']
    repository, sender, comment = (payload[key] for key in ('repository', 'sender', 'comment'))
    ids = (payload['installation']['id'], repository['id'], pull_number, comment['id'], sender['id'])
    if not all(map(positive_id, ids)):
        raise InvalidProof('INVALID_EVENT')
    installation, repo, pr, identifier, subject = map(str, ids)
    if installation != install or repositories.get(repo) != repository['full_name'] or repo not in repositories:
        raise InvalidProof('INVALID_PROOF')
    if pull_url != f"https://api.github.com/repos/{repositories[repo]}/pulls/{pr}":
        raise InvalidProof('INVALID_EVENT')
    if inline:
        base_id = pull['base']['repo']['id']
        if not positive_id(base_id) or base_id != repository['id'] or comment['pull_request_url'] != pull_url:
            raise InvalidProof('INVALID_EVENT')
        identifier = f'review:{identifier}'
    if (sender.get('type') != 'User' or sender.get('login', '').casefold() == 'ghost'
            or comment.get('performed_via_github_app') is not None or comment['user']['type'] != 'User'
            or not positive_id(comment['user']['id']) or comment['user']['id'] != sender['id']):
        return None
    if not isinstance(comment['body'], str) or not re.fullmatch(
            r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', comment['created_at'], re.ASCII):
        raise InvalidProof('INVALID_EVENT')
    created = int(datetime.fromisoformat(comment['created_at']).timestamp())
    if not now - 3600 <= created <= now + 30:
        return None
    text = comment['body']
    if (repo, pr) == (proof_repo, proof_pr):
        proof = re.fullmatch(r'/platform-link ([A-Za-z0-9_-]{43})', text.strip())
        if not inline and repository.get('private') is True and proof and abs(now - created) <= 300:
            return Comment(repo, pr, identifier, subject, '', created, proof[1])
        return None
    if text.lstrip().startswith('/platform-link'):
        return None
    return Comment(repo, pr, identifier, subject, text, created, None)

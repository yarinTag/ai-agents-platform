"""Content-free GitHub App lifecycle observations for workflow PR metrics."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import re

from .github_session_webhooks import positive_id
from .identity_proofs import InvalidProof

_SHA = re.compile(r'[0-9a-f]{40}')
_STAMP = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z')


@dataclass(frozen=True)
class PullObservation:
    installation_id: str
    repository_id: str
    repository: str
    pull_number: int
    pull_id: int
    head_ref: str
    head_sha: str
    opened_at: int
    event_key: str
    state: str
    occurred_at: int
    merge_sha: str | None = None


def _timestamp(value):
    if not isinstance(value, str) or not _STAMP.fullmatch(value):
        raise ValueError()
    return int(datetime.fromisoformat(value).timestamp())


def project_impact(raw, headers, settings, now):
    event = headers.get('x-github-event')
    if event not in ('pull_request', 'pull_request_review_comment'):
        return None
    secret, expected_installation, (repositories, proof_repo, proof_pr) = settings
    signature = 'sha256=' + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature.encode(), headers.get('x-hub-signature-256', '').encode()):
        raise InvalidProof('INVALID_PROOF')
    try:
        data = json.loads(raw)
        action = data['action']
        if action not in (('opened', 'reopened', 'closed') if event == 'pull_request' else ('created',)):
            return None
        pr, repo = data['pull_request'], data['repository']
        number, pull_id, repository_id, install = pr['number'], pr['id'], repo['id'], data['installation']['id']
        if not all(map(positive_id, (number, pull_id, repository_id, install))):
            raise ValueError()
        if str(install) != expected_installation or repositories.get(str(repository_id)) != repo['full_name']:
            raise InvalidProof('INVALID_PROOF')
        repository = repositories[str(repository_id)]
        if (str(repository_id), str(number)) == (proof_repo, proof_pr):
            return None
        pull_url = f'https://api.github.com/repos/{repository}/pulls/{number}'
        head_ref = pr['head']['ref']
        head_sha = pr['head']['sha']
        if (pr['url'] != pull_url or pr['base']['repo']['id'] != repository_id
                or not isinstance(head_ref, str) or not 0 < len(head_ref) <= 250
                or not isinstance(head_sha, str) or not _SHA.fullmatch(head_sha)):
            raise ValueError()
        opened = _timestamp(pr['created_at'])
        merge_sha = None
        if event == 'pull_request_review_comment':
            comment = data['comment']
            if not positive_id(comment['id']) or comment['pull_request_url'] != pull_url:
                raise ValueError()
            state, occurred, key = 'REVIEW_COMMENT', _timestamp(comment['created_at']), f'comment:{comment["id"]}'
        else:
            if (type(data['number']) is not int or data['number'] != number
                    or pr['state'] != ('closed' if action == 'closed' else 'open')):
                raise ValueError()
            if action == 'closed':
                if type(pr['merged']) is not bool:
                    raise ValueError()
                state = 'MERGED' if pr['merged'] else 'CLOSED'
                occurred = _timestamp(pr['merged_at'] if pr['merged'] else pr['closed_at'])
                if pr['merged']:
                    merge_sha = pr['merge_commit_sha']
                    if not isinstance(merge_sha, str) or not _SHA.fullmatch(merge_sha):
                        raise ValueError()
            else:
                state, occurred = 'OPEN', _timestamp(pr['updated_at'])
            key = f'{state}:{occurred}:{merge_sha or ""}'
        if not 0 < opened <= occurred <= now + 30:
            raise ValueError()
        return PullObservation(str(install), str(repository_id), repository, number, pull_id,
                               head_ref, head_sha, opened, key, state, occurred, merge_sha)
    except InvalidProof:
        raise
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise InvalidProof('INVALID_EVENT') from None

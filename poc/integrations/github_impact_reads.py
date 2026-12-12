"""Reconcile missing observations against an exact, authorized GitHub pull request."""
from dataclasses import replace

from .github_impact import PullObservation, _SHA, _timestamp
from .github_session_webhooks import positive_id
from .tool_definitions import ToolAccessError


def _pull(value, subject, binding, now):
    installation, repository_id = binding
    number, repository = subject['pull_number'], subject['repository']
    url = f'https://api.github.com/repos/{repository}/pulls/{number}'
    try:
        state = value['state']
        base, head = value['base'], value['head']
        if (not positive_id(value['id']) or not positive_id(value['number']) or value['number'] != number
                or value['url'] != url or not positive_id(base['repo']['id']) or str(base['repo']['id']) != repository_id
                or base['repo']['full_name'] != repository or base['ref'] != subject['target_ref']
                or head['ref'] != subject['branch'] or not _SHA.fullmatch(head['sha'])
                or state not in ('open', 'closed') or type(value['merged']) is not bool):
            raise ValueError()
        opened = _timestamp(value['created_at'])
        updated = _timestamp(value['updated_at'])
        if not subject['earliest'] - 30 <= opened <= subject['acknowledged'] + 30:
            raise ValueError()
        merge_sha = None
        if state == 'open' and not value['merged']:
            state, occurred = 'OPEN', updated
        elif state == 'closed' and value['merged']:
            state, occurred = 'MERGED', _timestamp(value['merged_at'])
            merge_sha = value['merge_commit_sha']
            if not _SHA.fullmatch(merge_sha):
                raise ValueError()
        elif state == 'closed':
            state, occurred = 'CLOSED', _timestamp(value['closed_at'])
        else:
            raise ValueError()
        if not 0 < opened <= occurred <= now + 30 or not opened <= updated <= now + 30:
            raise ValueError()
        key = f'{state}:{occurred}:{merge_sha or ""}'
        return PullObservation(installation, repository_id, repository, number, value['id'],
                               head['ref'], head['sha'], opened, key, state, occurred, merge_sha), updated
    except (ValueError, TypeError, KeyError, OverflowError):
        raise ToolAccessError('GitHub PR identity does not match the recorded publication.') from None


def read_observations(client, subject, binding, now):
    suffix = f'pulls/{subject["pull_number"]}'
    pull, watermark = _pull(client.get(suffix), subject, binding, now)
    records, partial = client.pages(suffix + '/comments', params={'sort': 'created', 'direction': 'asc'})
    observations = [pull]
    expected_url = f'https://api.github.com/repos/{pull.repository}/{suffix}'
    for item in records:
        try:
            if not positive_id(item['id']) or item['pull_request_url'] != expected_url:
                raise ValueError()
            occurred = _timestamp(item['created_at'])
            if not pull.opened_at <= occurred <= now + 30:
                raise ValueError()
        except (ValueError, KeyError, TypeError, OverflowError):
            partial = True
            continue
        observations.append(replace(pull, state='REVIEW_COMMENT', event_key=f'comment:{item["id"]}',
                                    occurred_at=occurred, merge_sha=None))
    if (pull, watermark) != _pull(client.get(suffix), subject, binding, now):
        raise ToolAccessError('GitHub PR changed during impact reconciliation.')
    return observations, partial

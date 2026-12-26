"""Fixed GitHub transport and exact remote evidence for shared publication."""
from urllib.parse import quote

from .provider_http import request_json
from .repo_workspace import _git


def _headers(token):
    return {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2026-03-10'}


def require_remote_ref(intent, token, *, base=False):
    branch = intent['base_branch'] if base else intent['branch']
    expected = intent['base_commit'] if base else intent['commit_oid']
    ref = 'heads/' + branch
    result = request_json('api.github.com', f'/repos/{intent["repository"]}/git/ref/{quote(ref, safe="/")}',
                          _headers(token))
    obj = result.get('object') if isinstance(result, dict) else None
    if (not isinstance(obj, dict) or obj.get('type') != 'commit' or obj.get('sha') != expected
            or result.get('ref') != 'refs/' + ref):
        raise ValueError('GitHub branch identity differs from the shared publication intent.')
    return expected


def push_candidate(root, intent, token):
    ref = f'refs/heads/{intent["branch"]}'
    _git({'gitdir': root / 'git', 'worktree': root / 'repo'},
         'push', '--no-verify', f'--force-with-lease={ref}:',
         f'https://github.com/{intent["repository"]}.git', f'{intent["commit_oid"]}:{ref}', token=token)


def _marker(intent):
    return f'<!-- ai-agents-shared-publication {intent["branch"]} {intent["frozen_digest"]} -->'


def _pr_receipt(value, intent):
    if not isinstance(value, dict):
        raise ValueError('GitHub did not return a valid shared Draft PR.')
    repository = intent['repository']
    for field, ref, commit in (
        ('head', intent['branch'], intent['commit_oid']),
        ('base', intent['base_branch'], intent['base_commit']),
    ):
        evidence = value.get(field)
        remote_repo = evidence.get('repo') if isinstance(evidence, dict) else None
        identity = remote_repo.get('full_name') if isinstance(remote_repo, dict) else None
        if (not isinstance(identity, str) or identity.casefold() != repository.casefold()
                or evidence.get('ref') != ref or evidence.get('sha') != commit):
            raise ValueError('GitHub Draft PR head or base differs from the intended revision.')
    number = value.get('number')
    url = value.get('html_url')
    body = value.get('body')
    canonical = f'https://github.com/{repository}/pull/{number}'
    if (value.get('draft') is not True or value.get('state') != 'open'
            or type(number) is not int or number < 1 or not isinstance(url, str)
            or url.casefold() != canonical.casefold()
            or not isinstance(body, str) or not body.endswith(_marker(intent))):
        raise ValueError('GitHub did not confirm the exact open Draft PR for this publication.')
    return {'number': number, 'url': canonical}


def create_draft(intent, token):
    result = request_json('api.github.com', f'/repos/{intent["repository"]}/pulls', _headers(token),
                          payload={'title': 'Verified workflow changes', 'head': intent['branch'],
                                   'base': intent['base_branch'], 'draft': True,
                                   'body': 'Changes from a verified workflow revision.\n\n' + _marker(intent)},
                          accepted=(201,))
    return _pr_receipt(result, intent)


def find_draft(intent, token):
    owner = intent['repository'].split('/', 1)[0]
    matches = request_json('api.github.com', f'/repos/{intent["repository"]}/pulls', _headers(token), params={
        'state': 'all', 'head': f'{owner}:{intent["branch"]}', 'base': intent['base_branch'], 'per_page': 2,
    })
    if not isinstance(matches, list) or len(matches) != 1:
        raise ValueError('GitHub has not established a unique Draft PR outcome. Reconciliation is required.')
    return _pr_receipt(matches[0], intent)

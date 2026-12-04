"""Exact Draft PR evidence matching without GitHub mutations."""
import pytest

from integrations.shared_workspace_github import _marker, _pr_receipt


def test_draft_receipt_requires_exact_remote_proof():
    intent = {
        'repository': 'owner/repo',
        'branch': 'agent/shared/example',
        'base_branch': 'main',
        'commit_oid': 'a' * 40,
        'base_commit': 'b' * 40,
        'frozen_digest': 'c' * 64,
    }
    value = {
        'number': 8,
        'html_url': 'https://github.com/Owner/Repo/pull/8',
        'state': 'open',
        'draft': True,
        'body': _marker(intent),
        'head': {'ref': intent['branch'], 'sha': intent['commit_oid'], 'repo': {'full_name': 'Owner/Repo'}},
        'base': {'ref': intent['base_branch'], 'sha': intent['base_commit'], 'repo': {'full_name': 'Owner/Repo'}},
    }
    assert _pr_receipt(value, intent) == {'number': 8, 'url': 'https://github.com/owner/repo/pull/8'}
    for field, replacement in [('draft', False), ('body', ''), ('number', True)]:
        with pytest.raises(ValueError, match='exact open Draft PR'):
            _pr_receipt({**value, field: replacement}, intent)
    for key in ('head', 'base'):
        with pytest.raises(ValueError, match='head or base'):
            _pr_receipt({**value, key: {**value[key], 'sha': 'd' * 40}}, intent)

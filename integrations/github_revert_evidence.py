"""Verify an inverse Git change using only immutable GitHub objects and exact ancestry."""
from dataclasses import dataclass
import re
from urllib.parse import quote

from .tool_definitions import ToolAccessError

SHA = re.compile(r'[0-9a-f]{40}')
_MODES = {'040000': 'tree', '100644': 'blob', '100755': 'blob', '120000': 'blob', '160000': 'commit'}
_MAX_TREES = 12
_MAX_CHANGES = 300
_DIRECTORY = ('040000', None)
_MAX_REVERT_CANDIDATES = 3


@dataclass(frozen=True)
class RevertDiscovery:
    candidate: str | None
    observed_tip: str | None
    partial: bool


def _sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ToolAccessError('GitHub did not return an exact Git object identity.')
    return value


def _commit(client, oid):
    value = client.get('git/commits/' + _sha(oid))
    try:
        parents = tuple(_sha(parent['sha']) for parent in value['parents'])
        if value['sha'] != oid or len(parents) > 2:
            raise ValueError()
        return parents[0] if parents else None, _sha(value['tree']['sha'])
    except (TypeError, KeyError, ValueError):
        raise ToolAccessError('GitHub commit parent or tree evidence is incomplete.') from None


def valid_target_branch(branch):
    return (isinstance(branch, str) and bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,249}', branch))
            and '..' not in branch and all(part and not part.startswith('.') and not part.endswith(('.', '.lock'))
                                           for part in branch.split('/')))


def _tip(client, branch):
    if not valid_target_branch(branch):
        raise ToolAccessError('A verified target branch is required.')
    value = client.get('git/ref/heads/' + quote(branch, safe='/'))
    try:
        if value['ref'] == 'refs/heads/' + branch and value['object']['type'] == 'commit':
            return _sha(value['object']['sha'])
    except (TypeError, KeyError):
        pass
    raise ToolAccessError('GitHub target branch identity could not be verified.')


def _ancestor(client, ancestor, tip):
    if ancestor == tip:
        return True
    value = client.get(f'compare/{_sha(ancestor)}...{_sha(tip)}', {'per_page': 1})
    try:
        return (value['base_commit']['sha'] == ancestor and value['merge_base_commit']['sha'] == ancestor
                and value['status'] == 'ahead' and type(value['behind_by']) is int and value['behind_by'] == 0)
    except (KeyError, TypeError):
        raise ToolAccessError('GitHub ancestry evidence is incomplete.') from None


def _tree(client, oid, cache):
    if oid is None:
        return {}
    if oid in cache:
        return cache[oid]
    if len(cache) >= _MAX_TREES:
        raise ToolAccessError('Git tree comparison exceeded its verification budget.')
    value = client.get('git/trees/' + _sha(oid))
    try:
        if value['sha'] != oid or value['truncated'] is not False or not isinstance(value['tree'], list):
            raise ValueError()
        entries = {}
        for item in value['tree']:
            name, mode = item['path'], item['mode']
            if (not isinstance(name, str) or not name or name in ('.', '..') or '/' in name or '\x00' in name
                    or name in entries or mode not in _MODES or _MODES[mode] != item['type']):
                raise ValueError()
            entries[name] = (mode, _sha(item['sha']))
    except (KeyError, TypeError, ValueError):
        raise ToolAccessError('GitHub tree evidence is incomplete.') from None
    cache[oid] = entries
    return entries


def tree_changes(client, old_tree, new_tree, cache):
    changes = {}
    pending = [('', old_tree, new_tree)]
    while pending:
        prefix, before, after = pending.pop()
        if before == after:
            continue
        old, new = _tree(client, before, cache), _tree(client, after, cache)
        if before is None and not new:
            path = prefix[:-1]
            changes[path] = (changes.get(path, (None, None))[0], _DIRECTORY)
        elif after is None and not old:
            path = prefix[:-1]
            changes[path] = (_DIRECTORY, changes.get(path, (None, None))[1])
        for name in old.keys() | new.keys():
            first, second = old.get(name), new.get(name)
            if first == second:
                continue
            path = prefix + name
            first_tree = first is not None and first[0] == '040000'
            second_tree = second is not None and second[0] == '040000'
            if first_tree or second_tree:
                pending.append((path + '/', first[1] if first_tree else None, second[1] if second_tree else None))
            leaf_before, leaf_after = None if first_tree else first, None if second_tree else second
            if leaf_before != leaf_after:
                changes[path] = (leaf_before, leaf_after)
            if len(changes) + len(pending) > _MAX_CHANGES:
                raise ToolAccessError('Git tree comparison exceeded its change budget.')
    return changes


def _is_inverse_on_tip(client, snapshot_tip, merged_sha, candidate_sha, tree_cache):
    if merged_sha == candidate_sha or not _ancestor(client, candidate_sha, snapshot_tip):
        return False
    original_parent, original_tree = _commit(client, merged_sha)
    revert_parent, revert_tree = _commit(client, candidate_sha)
    if original_parent is None or revert_parent is None or not _ancestor(client, merged_sha, revert_parent):
        return False
    _, original_base = _commit(client, original_parent)
    _, revert_base = _commit(client, revert_parent)
    original = tree_changes(client, original_base, original_tree, tree_cache)
    restored = tree_changes(client, revert_tree, revert_base, tree_cache)
    return bool(original) and original == restored


def verified_revert(client, branch, merged_sha, candidate_sha):
    """Return the observed target tip only if the candidate exactly reverses the merge."""
    tip = _tip(client, branch)
    if _is_inverse_on_tip(client, tip, merged_sha, candidate_sha, {}) and _tip(client, branch) == tip:
        return tip
    return None


def discover_revert(client, branch, merged_sha):
    """Search one pinned history page, then verify the strongest three candidates."""
    tip = _tip(client, branch)
    if tip == _sha(merged_sha):
        return RevertDiscovery(None, None, False)
    if not _ancestor(client, merged_sha, tip):
        return RevertDiscovery(None, None, True)
    rows, partial = client.pages('commits', maximum=1, params={'sha': tip})
    trailer = re.compile(rf'^This reverts commit {merged_sha}(?:[.,][ \t]*|[ \t]*$)', re.MULTILINE)
    hinted, recent = [], []
    seen = {merged_sha}
    for row in rows[:100]:
        oid, commit = row.get('sha'), row.get('commit')
        message = commit.get('message') if isinstance(commit, dict) else None
        if not isinstance(oid, str) or not SHA.fullmatch(oid) or not isinstance(message, str):
            partial = True
            continue
        if oid in seen:
            continue
        seen.add(oid)
        (hinted if trailer.search(message) else recent).append(oid)
    candidates = hinted + recent
    partial |= len(rows) > 100 or len(candidates) > _MAX_REVERT_CANDIDATES
    tree_cache = {}
    for candidate in candidates[:_MAX_REVERT_CANDIDATES]:
        try:
            verified = _is_inverse_on_tip(client, tip, merged_sha, candidate, tree_cache)
        except ToolAccessError:
            partial = True
            continue
        if verified:
            if _tip(client, branch) == tip:
                return RevertDiscovery(candidate, tip, partial)
            return RevertDiscovery(None, None, True)
    return RevertDiscovery(None, None, partial or _tip(client, branch) != tip)

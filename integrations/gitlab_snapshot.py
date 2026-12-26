"""Bounded GitLab snapshot reads shared by Runner and workflow workspaces."""
from .gitlab_read_contracts import GitLabReadError
from .gitlab_snapshot_contracts import (
    GitLabSnapshot, MAX_FILES, MAX_TOTAL_BYTES, MAX_TREE_NODES, decode_blob, validate_tree,
)


def read_snapshot_parts(client, ref, *, select=None):
    resolved = client.resolve_ref(ref)
    commit = resolved['commit_sha']
    client._authorize('repository_snapshot', commit)
    nodes, page = [], 1
    while page is not None:
        batch, page = client._read('repository_tree', f'{commit}:{page}')
        nodes.extend(batch)
        if len(nodes) > MAX_TREE_NODES or sum(x.kind == 'blob' for x in nodes) > MAX_FILES:
            raise GitLabReadError('GITLAB_SNAPSHOT_LIMIT')
    # Reject inconsistent graph/aliases before requesting any file content.
    try:
        validate_tree(nodes, commit)
    except ValueError:
        raise GitLabReadError('GITLAB_AMBIGUOUS_TREE') from None
    files, total = [], 0
    blobs = tuple(node for node in sorted(nodes, key=lambda x: x.path) if node.kind == 'blob')
    selected = blobs if select is None else tuple(select(tuple(nodes)))
    if len(selected) != len(set(selected)) or not set(selected) <= set(blobs):
        raise GitLabReadError('GITLAB_SNAPSHOT_SELECTION_INVALID')
    for node in selected:
        value = decode_blob(client._read('read_blob', f'{commit}:{node.oid}'), node)
        total += len(value.content)
        if total > MAX_TOTAL_BYTES:
            raise GitLabReadError('GITLAB_SNAPSHOT_LIMIT')
        files.append(value)
    client._authorize('repository_snapshot', commit)
    return commit, tuple(nodes), tuple(files)


def read_snapshot(client, ref):
    commit, nodes, files = read_snapshot_parts(client, ref)
    try:
        result = GitLabSnapshot(scope=client.scope, requested_ref=ref, commit_sha=commit,
                               tree=tuple(nodes), files=tuple(files))
        result.opaque_bytes()  # Ensure the bounded transport form is usable.
    except (ValueError, TypeError):
        raise GitLabReadError('INVALID_GITLAB_SNAPSHOT') from None
    client._authorize('repository_snapshot', commit)
    return result

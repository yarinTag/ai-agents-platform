"""Validate exact gitlink paths before attaching separately authorized sources."""
from pathlib import Path
import re

from workflows.git_clone_config import safe_path
from .tool_definitions import ToolAccessError

_COMMIT = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')


def checked_links(links, bindings):
    if (set(links) != set(bindings) or any(not safe_path(path) or not _COMMIT.fullmatch(commit)
                                          for path, commit in links.items())):
        raise ToolAccessError('Selected gitlinks must match the declared submodule paths exactly.')
    return links


def attach_submodules(root, bindings):
    """Move children into their validated mounts, including nested descendants."""
    root = root.resolve(strict=True)
    mounted = {}

    def destination(alias):
        if alias in mounted:
            return mounted[alias]
        if alias not in bindings:
            return root / alias
        parent, path = bindings[alias]
        target = destination(parent) / path
        if (not target.is_relative_to(root) or target.parent.resolve() != target.parent
                or target.exists() or target.is_symlink()):
            raise ToolAccessError('Submodule mount collides with source material.')
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        source = Path(root, alias)
        if source.is_symlink() or not source.is_dir():
            raise ToolAccessError('Submodule source directory was not materialized.')
        source.rename(target)
        mounted[alias] = target
        return target

    for alias in bindings:
        destination(alias)

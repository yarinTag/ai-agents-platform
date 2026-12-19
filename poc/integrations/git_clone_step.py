"""Materialize governed repositories as private, read-only source trees."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import re

from workflows.git_clone_config import safe_path
from .github_app_auth import CLONE_ACCESS, credential_for
from .git_submodules import attach_submodules, checked_links
from .repo_cache import checkout_repository, initialize_private_checkout
from .repo_workspace import RepositoryWorkspace, _git_env, _run, authorize_workspace
from .tool_definitions import ToolAccessError

MAX_FILES = 10_000
MAX_BYTES = 256 * 1024 * 1024
_OID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')


def _target(source):
    return RepositoryWorkspace(connector_id=source.connector_id, repository=source.repository, ref=source.ref)


def authorize_sources(db, execution_id, step, configuration):
    for source in configuration.repos:
        if source.provider == 'gitlab':
            from .gitlab_checkout import authorize_gitlab_checkout
            authorize_gitlab_checkout(db, execution_id, step, source)
        else:
            authorize_workspace(db, execution_id, step, _target(source))


def select_files(raw, roots):
    return _select_tree(raw, roots, {})[0]


def _select_tree(raw, roots, bindings):
    if not raw.endswith('\0') or len(raw) > 4 * 1024 * 1024:
        raise ToolAccessError('Repository tree listing is invalid or too large.')
    selected, links, names, directories, found, size = {}, {}, {}, set(), set(), 0
    for record in raw[:-1].split('\0'):
        header, tab, path = record.partition('\t')
        if not tab or not path:
            raise ToolAccessError('Repository tree listing contains an invalid entry.')
        matching = [root for root in roots if path == root or path.startswith(root + '/')]
        if (roots and not matching) or path == '.gitmodules':
            continue
        fields = header.split()
        link = len(fields) == 4 and fields[:2] == ['160000', 'commit'] and fields[3] == '-'
        blob = (len(fields) == 4 and fields[0] in ('100644', '100755') and fields[1] == 'blob'
                and fields[3].isascii() and fields[3].isdecimal() and len(fields[3]) <= 10)
        if not safe_path(path) or not (link or blob) or not _OID.fullmatch(fields[2]):
            raise ToolAccessError('Checkout contains an unsupported file, nested repository or path.')
        parts = path.split('/')
        prefixes = ['/'.join(parts[:index]) for index in range(1, len(parts) + 1)]
        if (path in selected or path in links or path in directories
                or any(item in selected or item in links for item in prefixes[:-1])
                or any(names.setdefault(item.casefold(), item) != item for item in prefixes)):
            raise ToolAccessError('Checkout contains duplicate paths or case aliases.')
        directories.update(prefixes[:-1])
        found.update(matching)
        if link:
            if path not in bindings:
                raise ToolAccessError('Selected gitlink has no declared submodule source.')
            links[path] = fields[2]
        else:
            selected[path] = None
            size += int(fields[3])
        if len(selected) > MAX_FILES or size > MAX_BYTES:
            raise ToolAccessError('Checkout exceeds its file or content limit.')
    checked_links(links, bindings)
    if not (selected or links) or found != set(roots):
        raise ToolAccessError('Checkout is empty or a selected sparse path is missing.')
    return list(selected), links


def _materialize(roots, bindings=None, observed=None):
    def materialize(bare, worktree, gitdir, commit, branch, *, run, env):
        bare_git = ['git', f'--git-dir={bare}']
        tree = run([*bare_git, 'ls-tree', '-r', '-l', '-z', '--full-tree', commit], env)
        files, links = _select_tree(tree, roots, bindings or {})
        size = initialize_private_checkout(bare, worktree, gitdir, run=run, env=env)
        local_git = ['git', f'--git-dir={gitdir}', f'--work-tree={worktree}']
        if files:
            run([*local_git, 'read-tree', commit], env)
            run([*local_git, 'checkout-index', '--force', '-z', '--stdin'], env,
                stdin=''.join(path + '\0' for path in files))
        (worktree / '.git').unlink()
        total = 0
        for path in files:
            entry = worktree / path
            if entry.is_symlink() or not entry.is_file():
                raise ToolAccessError('Checkout file could not be verified.')
            total += entry.stat().st_size
        if total > MAX_BYTES:
            raise ToolAccessError('Checkout exceeds its materialized content limit.')
        if observed is not None:
            observed.update(links)
        return size
    return materialize


def prepare_repositories(db, execution_id, step, configuration, root, *, require_active, pinned=None):
    """Stage every declared source in private directories before returning any result."""
    cache = os.environ.get('PLATFORM_REPO_CACHE_DIR') or str(Path(db.db_path).resolve().parent / 'repo_cache')
    if os.name != 'posix' and any(source.provider == 'github' for source in configuration.repos):
        raise ToolAccessError('GitHub object-cache checkouts require a POSIX backend.')
    root.mkdir(mode=0o700, exist_ok=False)
    sources = root / 'sources'
    sources.mkdir(mode=0o700)
    gitdirs = root / 'git'
    gitdirs.mkdir(mode=0o700)
    parents = configuration.submodule_parents()
    result = {}

    def checkout(source):
        require_active()
        pin = pinned[source.alias] if pinned is not None else None
        effective = source
        if source.alias in parents:
            parent, path = parents[source.alias]
            link_commit = result[parent]['submodules'][path]
            supplied = pin.get('commit') if isinstance(pin, dict) else pin
            if supplied is not None and supplied != link_commit:
                raise ToolAccessError('Recorded submodule commit differs from the parent gitlink.')
            effective = source.model_copy(update={'ref': link_commit})
            if pin is None:
                pin = {'commit': link_commit} if source.provider == 'gitlab' else link_commit
        if source.provider == 'gitlab':
            from .gitlab_checkout import stage_gitlab_checkout
            checkout_result = stage_gitlab_checkout(
                db, execution_id, step, effective, sources / source.alias, require_active, pin)
            return source.alias, {**checkout_result, 'ref': source.ref}
        workspace = _target(effective)
        connector, _ = authorize_workspace(db, execution_id, step, workspace)
        credential = credential_for(connector, source.repository)

        def authorize():
            require_active()
            current, _ = authorize_workspace(db, execution_id, step, workspace)
            credential.require_current(current)

        links = {}
        checkout_result = checkout_repository(cache, connector.organization_id, connector.id, source.repository, source.ref,
            sources / source.alias, gitdirs / source.alias, run=_run, git_env=_git_env,
            token=lambda: credential.issue(CLONE_ACCESS, authorize)[0], authorize=authorize,
            materialize=_materialize(source.sparse_paths, source.submodule_paths, links), depth=source.depth,
            single_branch=source.single_branch if pin is None else True,
            pinned_commit=pin)
        receipt = {'repository': source.repository, 'commit': checkout_result['commit'],
                   'ref': source.ref, 'branch': checkout_result['base_branch']}
        if links:
            receipt['submodules'] = links
        return source.alias, receipt

    with ThreadPoolExecutor(max_workers=min(4, len(configuration.repos))) as pool:
        pending = list(configuration.repos)
        while pending:
            ready = [source for source in pending if source.alias not in parents or parents[source.alias][0] in result]
            if not ready:
                raise ToolAccessError('Submodule dependencies could not be resolved.')
            current = dict(pool.map(checkout, ready))
            result.update(current)
            pending = [source for source in pending if source.alias not in result]
    attach_submodules(sources, parents)
    require_active()
    authorize_sources(db, execution_id, step, configuration)
    return {'repositories': result}

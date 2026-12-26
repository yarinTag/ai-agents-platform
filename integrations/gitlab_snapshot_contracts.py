"""Opaque bounded repository snapshots; no extraction, checkout or Git execution."""
import base64
import hashlib
import json
import re
import unicodedata
from pathlib import PurePosixPath
from typing import Literal

from pydantic import Field, field_validator, model_validator
from governance.sandbox_profile import FrozenContract
from .gitlab_read_contracts import GitLabReadError, GitLabReadScope, validate_ref

MAX_TREE_NODES = 2000
MAX_FILES = 1000
MAX_PAGES = 20
MAX_BLOB_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 6 * 1024 * 1024
OBJECT_PATTERN = r'^(?:[0-9a-f]{40}|[0-9a-f]{64})$'


def path_identity(path):
    if (not isinstance(path, str) or not path or len(path.encode('utf-8')) > 1024
            or len(path.split('/')) > 64
            or '\\' in path or any(ord(c) < 32 or ord(c) == 127 for c in path)
            or PurePosixPath(path).is_absolute() or str(PurePosixPath(path)) != path
            or any(part in {'.', '..'} or part.casefold() == '.git' or len(part.encode()) > 255
                   for part in path.split('/'))):
        raise ValueError('Safe exact relative repository path required.')
    return unicodedata.normalize('NFC', path).casefold()


class GitLabTreeNode(FrozenContract):
    path: str
    kind: Literal['tree', 'blob']
    mode: Literal['040000', '100644', '100755']
    oid: str = Field(pattern=OBJECT_PATTERN)

    @field_validator('path')
    @classmethod
    def safe_path(cls, value):
        path_identity(value)
        return value

    @model_validator(mode='after')
    def matching_mode(self):
        if (self.kind == 'tree') != (self.mode == '040000'):
            raise ValueError('Repository type/mode mismatch.')
        return self


class GitLabSnapshotFile(FrozenContract):
    path: str
    mode: Literal['100644', '100755']
    oid: str = Field(pattern=OBJECT_PATTERN)
    content: bytes = Field(max_length=MAX_BLOB_BYTES, repr=False)

    @model_validator(mode='after')
    def verify_blob(self):
        path_identity(self.path)
        header = b'blob ' + str(len(self.content)).encode() + b'\0'
        digest = hashlib.sha1(header + self.content) if len(self.oid) == 40 else hashlib.sha256(header + self.content)
        if digest.hexdigest() != self.oid:
            raise ValueError('Git blob identity mismatch.')
        if self.content.startswith(b'version https://git-lfs.github.com/spec/v1'):
            raise ValueError('Unresolved LFS pointers are not repository content.')
        return self


class GitLabGitlink(FrozenContract):
    path: str
    kind: Literal['commit']
    mode: Literal['160000']
    oid: str = Field(pattern=OBJECT_PATTERN)

    @field_validator('path')
    @classmethod
    def safe_path(cls, value):
        path_identity(value)
        return value


def validate_tree(nodes, commit):
    paths, aliases = {}, set()
    for node in nodes:
        alias = path_identity(node.path)
        if node.path in paths or alias in aliases or len(node.oid) != len(commit):
            raise ValueError('Duplicate/ambiguous repository path or object format.')
        paths[node.path] = node
        aliases.add(alias)
    for node in nodes:
        for parent in PurePosixPath(node.path).parents:
            if str(parent) != '.' and (str(parent) not in paths or paths[str(parent)].kind != 'tree'):
                raise ValueError('Repository path lacks its directory tree.')


class GitLabSnapshot(FrozenContract):
    schema_version: Literal[1] = 1
    scope: GitLabReadScope
    requested_ref: str
    commit_sha: str = Field(pattern=OBJECT_PATTERN)
    tree: tuple[GitLabTreeNode, ...] = Field(max_length=MAX_TREE_NODES)
    files: tuple[GitLabSnapshotFile, ...] = Field(max_length=MAX_FILES, repr=False)

    @model_validator(mode='after')
    def exact_tree(self):
        validate_ref(self.requested_ref)
        if re.fullmatch(OBJECT_PATTERN, self.requested_ref) and self.requested_ref != self.commit_sha:
            raise ValueError('Snapshot differs from the pinned commit.')
        validate_tree(self.tree, self.commit_sha)
        expected = {(x.path, x.mode, x.oid) for x in self.tree if x.kind == 'blob'}
        actual = {(x.path, x.mode, x.oid) for x in self.files}
        if len(actual) != len(self.files) or actual != expected or sum(len(x.content) for x in self.files) > MAX_TOTAL_BYTES:
            raise ValueError('Snapshot content inventory or byte limit mismatch.')
        return self

    def opaque_bytes(self):
        # Revalidate model_copy/model_construct at the trust boundary.
        value = GitLabSnapshot.model_validate(self.model_dump())
        # Plan/attempt are authority metadata on this object, not input bytes:
        # embedding the plan hash would make plan.input_sha256 self-referential.
        source = {key: value.scope.model_dump()[key] for key in
                  ('organization_id', 'connector_id', 'project_id', 'origin', 'ca_sha256')}
        body = dict(schema_version=1, source=source, requested_ref=value.requested_ref,
            commit_sha=value.commit_sha, state_type='opaque-data', trust_level='untrusted',
            tree=[x.model_dump() for x in sorted(value.tree, key=lambda x: x.path)],
            files=[dict(path=x.path, mode=x.mode, oid=x.oid, size=len(x.content),
                sha256=hashlib.sha256(x.content).hexdigest(), content_base64=base64.b64encode(x.content).decode())
                for x in sorted(value.files, key=lambda x: x.path)])
        encoded = json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        if len(encoded) > MAX_SNAPSHOT_BYTES:
            raise GitLabReadError('GITLAB_SNAPSHOT_LIMIT')
        return encoded


def decode_tree_page(body, headers, page, *, allow_gitlinks=False):
    if (not isinstance(body, list) or len(body) > 100 or headers.get('x-page') != str(page)
            or headers.get('x-per-page') != '100' or 'x-next-page' not in headers):
        raise GitLabReadError('INVALID_GITLAB_TREE_PAGE')
    next_page = headers['x-next-page']
    if next_page not in {'', str(page + 1)} or next_page and (not body or page >= MAX_PAGES):
        raise GitLabReadError('GITLAB_TREE_PAGINATION_LIMIT')
    try:
        nodes = tuple((GitLabGitlink if allow_gitlinks and x['type'] == 'commit' else GitLabTreeNode)(
            path=x['path'], kind=x['type'], mode=x['mode'], oid=x['id']) for x in body)
    except (ValueError, KeyError, TypeError):
        raise GitLabReadError('INVALID_GITLAB_TREE_ENTRY') from None
    return nodes, int(next_page) if next_page else None


def decode_blob(body, node):
    try:
        if type(body) is not bytes or len(body) > MAX_BLOB_BYTES:
            raise ValueError()
        return GitLabSnapshotFile(path=node.path, mode=node.mode, oid=node.oid, content=body)
    except (ValueError, TypeError):
        raise GitLabReadError('INVALID_GITLAB_BLOB') from None

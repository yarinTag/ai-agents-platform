# AI-62 pinned opaque GitLab snapshot source

Status: inactive source only, extending [the reader](ai-62-gitlab-read.md).
No GitLab calls, test/import/build, Git execution, checkout or runtime verification.

`GitLabReadClient.snapshot(ref)` resolves the requested ref once, then reads the
recursive tree only at that full commit. The fixed numeric project and explicit
origin/CA remain bound to the same plan. Every HTTP request has the reader's
current authorization/lifetime checks and fresh PRIVATE-TOKEN. Additional semantic
checks are repository_snapshot(commit), repository_tree(commit:page) and
read_blob(commit:object_id). The production validator must authorize whole-repository
read at the pinned commit, including tree names; no per-path permission projection
or hidden partial tree is supported. No production validator is supplied yet.

The tree endpoint is `/api/v4/projects/{id}/repository/tree` with a frozen commit,
recursive=true, per_page=100 and explicit page. X-Page/X-Per-Page/X-Next-Page must
agree with sequential pagination. Missing headers, nonsequential pages, redirects,
empty intermediate pages and cap exhaustion reject. Provider Link URLs are never
followed. At most20 pages/2000 nodes/1000 files; nothing is silently truncated.
These endpoints follow [GitLab's repository API](https://docs.gitlab.com/api/repositories/)
and [pagination contract](https://docs.gitlab.com/api/rest/#pagination).

Only tree/040000 and blob/100644 or100755 entries are accepted. Symlinks and
submodules reject. Relative POSIX paths must remain exact, bounded to1024 UTF8
bytes/255 per component, with no traversal, control/backslash, .git component,
duplicate or Unicode-NFC/casefold alias. Every non-root parent must be an explicit
tree. This conservative profile also rejects legitimate case-sensitive aliases;
it does not normalize or overwrite them. File/dir mode is provenance only, never
an instruction to grant executable permissions or load configuration.

Raw `/repository/blobs/{oid}/raw` content is fetched instead of JSON blob content:
GitLab documents that its JSON blob representation can transcode text encodings.
Exact raw bytes are checked against the Git blob object ID, including its
`blob {size}\0` header. SHA1/40 and SHA256/64 formats must match the commit's object
format. This is integrity under the trusted GitLab API's commit/tree association,
not signed-commit verification or an independently reconstructed root-tree proof.
LFS pointers reject rather than stand in for missing content. No LFS download,
Git filters, hooks, archive extraction or submodule traversal occurs.

Per-file raw content is limited to512 KiB, total to4 MiB and canonical opaque
encoding to6 MiB; larger repositories fail explicitly. The result is a frozen
GitLabSnapshot with a complete tree/file inventory and immutable private byte
content. `opaque_bytes()` revalidates contracts and encodes canonical untrusted
data: stable organization/connector/project/origin/CA identity, requested ref,
commit, tree entries and base64 files with SHA256. Attempt/plan authority remains
on the private object and is excluded from encoded source bytes to avoid a
circular dependency with plan.input_sha256. The outer attempt input envelope
separately binds those bytes to the final immutable plan.

The return can be an explicit source byte part in the input-envelope format, but
no production admission/broker currently captures that inventory or composes it.
Data does not become system instructions, agent config or restored home. There
is no writable/read-only filesystem copy, mount enforcement, cache, upload,
credential delivery, Job or workflow activation. Real GitLab concurrency/revocation
and isolation acceptance, current production authority and input staging remain.

Pure test_gitlab_snapshot_contracts.py covers known Git blob identity, tampering,
path/type/submodule/symlink rejection, pagination, complete inventory, aliases and
noncircular encoding. Real loopback TLS error-only cases cover the pinned tree
and raw-blob routes. CI configuration selects these sources, but none were run.
The manual real-GitLab read test may additionally acquire a small snapshot only
with `GITLAB_TEST_SNAPSHOT=bounded-read-only` plus its existing explicit isolated
project opt-in/settings. It remains excluded from CI and was not executed.
The opt-in [workflow GitLab adapter](../repo-workspaces.md#gitlab-project-snapshots)
reuses the bounded tree and blob reader for private source materialization.
The Runner snapshot API retains its attempt-bound opaque receipt.
Workflow source trees can admit explicitly bound gitlinks for separately
authorized submodules. Runner snapshots continue to require regular files
and directory trees.
## Optional workflow and Runner blob cache

Set PLATFORM_GITLAB_BLOB_CACHE=1 on the trusted reader to reuse verified raw
blob bytes in that process. The cache holds up to 2048 entries and 32 MiB
of content. An entry becomes unusable after five minutes. Expiry is checked
on lookup. The cache uses a process-private keyed digest over tenant, connector,
numeric project, origin, CA digest and credential. No token is stored in it.
Every request resolves the requested ref and reads the current tree from GitLab
before looking up content. Errors stop the attempt. Only authorized selected
blobs can hit the cache. Each hit verifies the Git object ID again and uses
the path and mode from this attempt's tree. Workflow materialization writes
independent files. Cache reuse grants no mount or execution privilege.

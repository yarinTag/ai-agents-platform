# AI-62 private source preparation copy

Status: inactive source implementation, not operational acceptance. No test,
import/build, filesystem preparation, GitLab/cluster request or runtime executed.

`integrations.source_copy.PreparedSourceCopy(snapshot, parent, current)` explicitly
creates one private disposable source copy from the validated frozen GitLabSnapshot.
The existing parent must be an operator-selected preparation directory owned by
the backend OS account with no group/other mode permissions. There is no default
root, mkdir fallback, user-supplied destination name or reuse of an existing copy.
Directory opens use O_DIRECTORY/O_NOFOLLOW and all child operations use directory
file descriptors. A random child starts at0700. Each file is newly created with
O_EXCL/O_NOFOLLOW, fully written and fsynced, then mode0400. Directories finish at
0500; original100755 Git mode is provenance and grants no executable permission.
No Git metadata, archive extraction, symlink, hardlink, hooks, filters, credentials,
home/plugin/cache or restored artifact config is created.

The mandatory host callback `current(scope, commit_sha, snapshot_sha256)` must
return exactly True and check current/frozen principal/agent/connector/project/
version authority, attempt ownership/lease/deadline/recovery and the captured
input inventory/digest. It runs before creation, each directory/file write and
before/after verification. There is no permissive default or production validator.
The implementation revalidates snapshot shape/content before the first write.
Changes to policy after return still require point-of-use checks at actual staging.

`verify()` checks that the parent path still identifies its pinned private
directory and the generated name still identifies the original root inode/device.
It checks exact directory contents and modes, file ownership/mode/type, recorded
inode/device, link count1, size and every content byte. It returns internal
snapshot digest, root device/inode, file count and byte count only. `.path` and
the handle/fds are backend-private and must never become a client-selected path
or an authorization token. The handle is a context manager; no global registry,
startup/workflow path, automatic retry or runner lifecycle transition uses it.
Failed context entry also closes the owned copy, because Python would not call
context exit after an entry error. Cleanup failure remains explicit.

`close()` removes the private copy via directory descriptors without following
links and fsyncs the parent. Revoked read authority does not prevent cleanup of
this owned preparation data. A replaced root is neither adopted nor deleted.
Failed/ambiguous cleanup raises categorical SOURCE_PREPARATION_CLEANUP_PENDING
with private path/inode evidence for explicit reconciliation; failure is not
silently ignored or automatically reclaimed. The backend account and preparation
parent are trusted/exclusive: this is not an atomic conditional-unlink defense
against another malicious process with the same OS credentials or a hostile host.

Mode0400/0500 does not isolate the owning backend account, prove a read-only mount,
or prevent a privileged process from changing data. This is a source preparation
primitive, not a usable agent sandbox or enforcement of the AI-62 mount criterion.
Do not launch an engine with this directory as home/config or automatically load
repository instructions/plugins. Actual independent Job input delivery and
read-only mount enforcement, VM isolation, kernel/node acceptance and partition-
safe cleanup remain gates. Removing a local copy says nothing about Ready,
Running, Released or processes/VMs elsewhere. Existing closed Job profiles and
production GitHub checkout/cache behavior are unchanged.

Unexecuted test_source_copy.py uses real private files plus disposable PostgreSQL
authority, checking independent inodes/no hardlinks, non-executable files,
tamper/extra-file detection, current policy revocation, private/non-symlink parent
and replaced-root preservation. Required PostgreSQL CI selects it, but was not
run. OS mode assertions do not stand in for real read-only mount acceptance.

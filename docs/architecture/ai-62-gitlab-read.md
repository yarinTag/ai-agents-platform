# AI-62 fixed-origin GitLab metadata/ref source

The opt-in workflow adapter shares the transport described here and uses
execution and revision authority. This document describes the separate
Runner plan contract. See [workflow GitLab snapshots](../repo-workspaces.md#gitlab-project-snapshots).

Status: inactive source only. No service calls, tests/imports/build, credentials,
workflow changes, Git commands or runtime verification occurred.

The later [opaque snapshot extension](ai-62-gitlab-snapshot.md) adds pinned tree
and raw-blob reads to the same private client, without checkout/runtime wiring.

The existing production repository/cache path is GitHub.com-specific. This new
reader does not expand that path or reuse its credential/URL assumptions.
`integrations.gitlab_read.GitLabReadClient(plan, connection, connector_id,
project_id, token_provider, current)` binds a single explicit numeric project to
an immutable attempt plan, organization, connector, root HTTPS origin and CA hash.
No caller URL/path, global project discovery, auto-default branch or host fallback.

GitLabConnection requires explicit CA PEM, hostname verification, TLS1.2 minimum,
1–10-second I/O timeout and1–30-second response budget. Only supplied CAs load;
redirects, environment proxy/CA config, cookies as authentication and automatic
retries are disabled. Response checks between raw reads enforce1 MiB JSON and
time bounds; one pending blocking I/O can exceed the budget, so this is not a hard
total deadline. Compression, duplicate keys, nonfinite numbers and non-object
metadata JSON reject. Snapshot trees use strictly validated arrays; blob reads
use bounded raw bytes. Only categorical errors escape; no provider body/header/token URL.

Each GET requires current(scope, operation, subject) to return exactly True before
credentials, immediately before HTTP, and after receiving data. The host validator
must intersect frozen/current personal/agent/connector/project/ref authority,
budget, attempt lease/recovery epoch, and configured origin/CA. The plan lifetime
is checked around callback evaluation. The PRIVATE-TOKEN comes freshly from an
explicit host callback; rotation before releasing a successful response rejects
the result. No production PostgreSQL validator or credential broker is supplied.
This callback is not an end-user authorization flag or protection against trusted
backend code deliberately bypassing the service. Already-dispatched reads cannot
be recalled by a later revocation.

`project()` uses GET `/api/v4/projects/{numeric_id}` and requires matching integer
ID. It returns only project_id, bounded ASCII path_with_namespace and optional
validated default_branch. Provider clone URLs and other metadata are omitted.
The project API is documented by [GitLab](https://docs.gitlab.com/api/projects/).
`resolve_ref(ref)` uses GET
`/api/v4/projects/{id}/repository/commits/{encoded_ref}` and returns the requested
ref and full40- or64-lowercase-hex commit ID with fixed project/connector/origin.
A full hash request must match the response exactly. GitLab documents branch/tag
resolution in its [Commits API](https://docs.gitlab.com/api/commits/#retrieve-a-commit).
Private-token header authentication follows its
[REST authentication contract](https://docs.gitlab.com/api/rest/authentication/).

The first ref grammar is intentionally narrow: bounded ASCII letters/numbers,
dot/underscore/hyphen/slash; no dot traversal, hidden or .lock segments, repeated
slashes, trailing slash/dot or URL/query/control syntax. Slashes are percent
encoded as one path parameter. Customer subpath installations and other legal Git
ref spellings require a separately reviewed extension; no silent normalization.

The metadata/ref interface does not provide repository bytes; the later snapshot
extension handles bounded opaque raw content. No archive extraction, submodule/LFS handling, cache, checkout,
mount enforcement, write, MR/PR effect, tool registration or workflow admission is
implemented by this slice. A successful ref read alone does not complete AI-62.
Next gates: exact current production resource validator and credential broker,
real selected GitLab identity/ref evidence, clean independent input copies and
read-only enforcement, pinned provenance and artifact-input integration.

Pure test_gitlab_read_contracts.py and actual loopback TLS error-only
test_gitlab_read_https.py are selected in runtime CI, but were not run. No
successful GitLab response is simulated in integration cases. Manual
test_gitlab_read_live.py is excluded from that selection and requires explicit
`GITLAB_TEST_READS=isolated-project-only`, SERVER, CA_FILE, TOKEN_FILE, PROJECT_ID,
REF with `GITLAB_TEST_` prefixes. It performs only real project/ref/pinned-commit
reads against that authorized project. It was not executed and supplies no
checkout, revocation/cache, write or customer-acceptance evidence.

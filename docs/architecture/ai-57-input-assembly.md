# AI-57/58/65 opaque input assembly source

Status: inactive. Local canonical-payload, temporary-file and SQLite contracts
were exercised. Real PostgreSQL and cluster acceptance remain separate.

`runner.input_payload.encode_input_payload(plan, installation_id, sources, base)`
returns canonical UTF-8 JSON bytes. Version1 contains explicit scope (organization,
attempt, installation, initiator, agent, environment, domain, base_version,
config_revision), source data and optional exact base. It excludes input_sha256 to
avoid a circular checksum; admission must calculate the envelope digest before
persisting its final immutable plan. This pure renderer is not admission authority.
The complete plan hash separately binds that checksum to image/profile/lifetime.

Sources are at most64 unique entries with exactly source/content. Each source has
resource_id, version, classification and intended_use, with the same bounded
control-free string grammar as the access service. Every prompt/task/repository
part needs a tracked descriptor; no free untracked prompt channel exists in this
envelope. Entries sort canonically by descriptor. Individual source data is at
most8 MiB, total raw and final encoded envelope at most16 MiB; limits reject, never
truncate. Byte size, SHA256 and base64 content are stored for each part. No name,
destination path, instruction role, executable/config type or restore flag exists.

Base0 requires no inherited artifact. A positive base requires the exact read_base
result, matching version, scope, manifest hash, content hash/size and the fixed
opaque-data/untrusted classification. This function only checks data consistency;
it cannot prove current access, promotion authority or completeness by itself.

`storage.artifact_input_assembly.PostgresArtifactInputAssembler(artifacts)` requires
the transactional access service. `assemble(org, attempt, token, epoch, *, sources)`
reads the exact base via read_base and validates the existing immutable input
receipt on a fresh current-policy transaction. The closed first envelope accepts
only that base parent (or no parents for base0), never silently omits extra
selected parents. The canonical supplied descriptors union inherited base sources
must equal the bound input access inventory. The final byte SHA256 must equal
RunnerPlan.input_sha256. Missing, altered or widened inputs reject.

Current source grants, audience, ancestor integrity/retention and quarantine are
checked for the complete inventory and base, followed by current ownership and
lifetime validation before bytes return. A revocation between the initial base
read and final check therefore denies assembly. Returned bytes cannot be recalled
after transaction completion; actual delivery still needs point-of-use fencing.

## Disposable host preparation

`PostgresClusterProvisioner.prepare_input` requires a current Preparing/Provision
attempt with all four acknowledged guard resources and an assembler that
shares its PostgreSQL authority journal. The server writes the assembled
envelope once to a temporary file under the supplied host directory. AES-GCM
uses a fresh in-memory key and authenticates the immutable plan hash and
installation. The file is private to the host and closes on context exit.
The preparation handle exposes only a verified byte count and digests.

Read-back reads and decrypts the actual file contents and checks the file
identity, length, immutable envelope checksum and strict canonical schema.
It validates exact scope, individual byte hashes and the untrusted data
classification without extracting paths or configuration. The provisioning
transaction then rechecks current authority, acknowledged resources,
bound sources, exact promoted base provenance and quarantine. Revocation
denies read-back and an unsuccessful initial preparation closes its file.
The attempt remains Preparing. A local read-back supplies no mount or delivery
attestation for a Kubernetes Job.

## Private recipient delivery

`PostgresClusterProvisioner.deliver_input` accepts only the verified host
copy and an explicit `RunnerInputDeliveryClient`. The transaction validates
the current Provision operation, acknowledged guards and input access before
recording `runner-input:<attempt_id>` as IN_FLIGHT. The exact request binds
the tenant, installation, recipient, attempt, namespace UID, owner/recovery
epochs, operation-token hash, plan and input checksums, length and deadline.

The client sends the opaque bytes over HTTPS with an explicit CA and client
certificate to the single private delivery route. The destination route
requires an injected authenticated peer resolver. Its PostgreSQL resolver
checks the peer against the exact IN_FLIGHT attempt and rechecks source
inventory, promotion and quarantine before writing and after read-back.
The recipient owns a dedicated private capsule directory, an explicit
64-byte AES-SIV key and an Ed25519 signing key. It writes the encrypted bytes,
reads the stored object and independently verifies the plaintext against
the bound plan. Repeated delivery of identical ciphertext during an active
claim resolves to the same immutable capsule locator.

The response carries the signed request fingerprint, encrypted capsule
locator and verification time. The client accepts only the pinned
recipient key and a timestamp between durable dispatch and its current
clock, bounded by the absolute deadline. Deployments must maintain
synchronized clocks. The host settles the signed evidence in the existing
effect journal. Unconfirmed sending or receipt verification fences replay;
a stored capsule with no settled receipt is handled as uncertain.

No application startup mounts the private route. The delivery receipt
identifies recipient storage at read-back time.

## Workload input consumption

The separately mounted `POST /internal/runner/input/v1/consume` route accepts
only trusted workload ingress and an expiring proof signed by a separately
configured Ed25519 attester. The proof identifies the receiver, authenticated
peer digest, immutable plan, installation, namespace and Job UIDs, exact Pod
and node, owner and recovery epochs, and current Start operation digest.
The ingress identity must uniquely identify that workload instance. The
deployment must establish node and workload attestation from independent
platform evidence. [SPIFFE workload attestation](https://spiffe.io/docs/latest/spire-about/spire-concepts/#workload-attestation)

The broker requires a current Ready attempt with an active Start operation,
the exact durable acknowledged Job and the settled delivery effect. The
effect stores the original delivery binding, signed read-back and dispatch
time. The host reads the current Kubernetes namespace, Job and Pod using
fixed paths. It verifies the Job ownership, Pod instance, placement, token
settings and sandbox security fields. Both the observed Job template and Pod
must match the plan's container configuration, including entrypoint, arguments,
environment, mounts and resource bounds, after normalizing the supported API
defaults and equivalent Kubernetes quantities. The Running decision checks
the same boundary before settlement. The broker reopens the capsule using its
original authenticated data, checks the exact payload, repeats the live
workload observation, and rechecks PostgreSQL policy, artifact provenance
and sources before release. The receiver exposes no caller-selected blob
locator and records no new effect for repeated reads under the same
current workload authorization.

The bootstrap client uses explicit mutual TLS and checks the returned bytes
against its trusted immutable Runner plan. The data remains opaque and
untrusted. The private route, attestation issuer, and VM image integration
remain deployment work. Disposable Kata CI uses the actual bootstrap client
inside a digest-pinned fixture image. Its privileged test relay carries TLS
records through the exact owned Pod's exec channel, preserving private
network denial. The fixture engine reads the verified input and emits a
digest and boot identity for the test monitor before signed Running.
A Pod being in Running phase alone supplies no evidence of VM isolation or
successful input consumption by the engine.

Ready remains a pre-Job decision. It requires current installed input and
admission prerequisites. The private `POST /internal/runner/input/v1/observe`
route uses the same mutual TLS, bound recipient and current source authority
to reopen the settled capsule. It signs the original delivery and capsule
digests, the request challenge and the observed timestamp, without returning
payload bytes. An authenticated Start-phase fetch happens after the owned Job
exists, before an independent engine-start observation can settle Running.
Running closes the Start-phase input broker window.

## Private capsule retirement

The receiver's in-process retirement operation derives the ciphertext digest
from the original signed read-back. A PostgreSQL resolver holds the exact
revoked revision while it checks the cleanup peer, termination evidence,
settled effects and owned Namespace UID. An expired delivery can supply its
historical read-back. The receiver serializes publication and retirement within
the tenant's private POSIX directory, persists a zero-byte delivery marker,
unlinks the ciphertext and syncs the directory again. A repeated request may
complete a prior interrupted removal. The marker blocks delayed publication,
including after receiver restart, and must remain in the receiver store.

The receiver returns an Ed25519 receipt over the delivery digest, ciphertext
digest, attempt revision and retirement time. Independent release monitoring
can verify this receipt as storage evidence. Disposable Kata acceptance also
exercises a signed client-certificate revocation list on the private receiver,
verifies the specific workload credential is rejected at TLS while the
controller remains authenticated, and settles Released through the independent
monitor channel. Installation-specific credential issuance and revocation
policy remain deployment responsibilities.
[Ready contract](ai-56-runner-lifecycle.md#verified-preparation-and-ready)

There is no model tool, default credentials, input file extraction, restored
home/config/plugins/session. Opaque data may still contain
hostile instructions; encoding does not eliminate prompt injection. A future
adapter must keep this data out of tool/config/system authority. Clean GitLab
checkout/ref resolution, authorized planning capture before immutable plan creation,
production policy validators and Kubernetes input delivery to the VM and
admission remain separate gates. The existing closed Job
bundle is not expanded and no production path calls the assembler.

test_runner_input_payload.py defines deterministic/checksum/scope and
closed-shape cases. test_artifact_input_assembly.py uses real isolated PostgreSQL
and local blobs for exact bytes, bound source inventory, current revocation and
opaque base provenance. Required PostgreSQL CI selects these cases and the
temporary-file contracts. The PostgreSQL cases were collected locally and
remain pending execution against the actual service.

# AI-57/58/65 opaque input assembly source

Status: inactive, source review only. No tests/imports/build, database operations,
provider/cluster calls, restore, upload or runtime verification were performed.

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

There is no HTTP/model tool, default credentials, input file extraction, restored
home/config/plugins/session or Ready transition. Opaque data may still contain
hostile instructions; encoding does not eliminate prompt injection. A future
adapter must keep this data out of tool/config/system authority. Clean GitLab
checkout/ref resolution, authorized planning capture before immutable plan creation,
production policy validators, broker delivery, disposable copy verification and
Kubernetes input mounts/admission remain separate gates. The existing closed Job
bundle is not expanded and no production path calls the assembler.

Unexecuted test_runner_input_payload.py defines deterministic/checksum/scope and
closed-shape cases. test_artifact_input_assembly.py uses real isolated PostgreSQL
and local blobs for exact bytes, bound source inventory, current revocation and
opaque base provenance. Required PostgreSQL CI selects both; configuration is not
executed verification or acceptance of AI-57/58/65 or AI-50.

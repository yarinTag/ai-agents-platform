# AI-73 custom engine pilot

Only a VM-isolated, tool-free and input-free Job is eligible for this protocol.
No shared host kernel, source snapshot, network, broker token, user mount or
command override is authorized. Keep this controller separate from source delivery.
No custom backend is registered for general workflow use.

Build the [example](../deploy/custom-engine/Dockerfile) in an authorized offline
builder with BUILDER set to a digest-pinned Linux image containing a static C
toolchain. Export a single-platform OCI layout. The sample should report sum=29.
Inspect provenance and approve the source hash and build identity independently.
The sample has not been built or run on the target cluster.

Sign the OCI layout under image and metadata under engine/manifest.json using the
air-gap bundle builder. The manifest uses protocol agents.events.v1, organization_id,
the digest-pinned image reference, architecture (amd64 or arm64), entrypoint
/opt/engine/run, input none, output jsonl, capabilities [progress, usage],
source_sha256 and builder_id. Keep the bundle read-only. Use an independent trust
policy containing publishers, reviewers, revoked, revoked_images and engines.
Index engines by organization then exact image. Each grant binds bundle_sha256,
publisher fingerprint, builder_id, source_sha256 and architecture.

Use runner.custom_engine.enroll before selecting an approved installation profile.
Compose custom_policy with the existing current_policy on every Start check.
Reload trust on each check. On revocation deny new starts and fence existing
attempts through the Runner stop path. Never grant access based on a manifest.

Pass a bounded stdout stream (16 KiB line limit) to runner.custom_events.supervise.
Host callbacks must check current authority, observe the exact container exit,
verify independent termination for this plan and journal Stop on failure.
The Job has a ten-second termination grace period. Require independent process
tree termination and release evidence even when the reader returns or times out.
The supervisor checks authority at least once per second while waiting. Events
must arrive within 30 seconds and before the attempt deadline. Maximum 16 events
per second, 512 total and 256 KiB. Emit one ready, optional monotonic progress,
one usage and one result as UTF-8 JSON lines. See the example for fields.
Completed, blocked and failed are distinct outcomes. Only exit zero and verified
termination allow delivery. Treat text as untrusted and usage as informational.

Use runner.custom_controller.CustomController with one installation's starter,
monitor, cleanup authority, signed OCI bundle and trust reader. Use the returned
controller's starter for every Start check. Its consume method accepts an
already monitored Running attempt with an empty verified input envelope and
no personal pilot task. Use a single asyncio stream pair from a trusted mTLS
relay for the original container. Bind the signed peer identity to sha256:
followed by the lowercase SHA-256 of the relay certificate DER. The relay
must independently attest and bind this certificate to one Pod and container.
Never give the engine a cluster credential. The host checks live Pod identity,
Job owner, container ID, restart count and terminal state. Attach while the
signed start observation is less than 30 seconds old and its workload proof
is valid. The controller checks current trust, installation, recovery epoch
and the signed receipt digest under the attempt lock. It increments the
revision and records WORKLOAD_STREAM_RESERVED once per attempt. A rejected
second attachment closes only the new connection. Failure after reservation
revokes the owner for cleanup. A crash leaves the reservation in place.
Use recovery and cleanup instead of reconnecting or replaying output.
Only the independent termination monitor can confirm
termination. Continue the normal protection-resource cleanup and release
procedure before publishing a result.

Offline fixtures check enrollment, decoding and exact terminal status handling.
Target qualification still needs the installation relay, image execution,
revocation, denied access tests, stalled process termination and cleanup observations.

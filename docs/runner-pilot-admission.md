# AI-64 isolated admission pilot

This opt-in PostgreSQL profile exercises admission and durable work ownership.
It requires an activated [v5 installation](architecture/postgres-installation-authority.md),
permanent [OIDC identity](installation-oidc.md), and explicit initialization
of the Runner and artifact schemas in the same restricted namespace.
Initialize with the migration role before registering routes. Do not expose
this profile to users without a qualified controller and inference broker.

## Installation

Set PLATFORM_RUNNER_PROFILES_CONFIG to the absolute operator-owned JSON file
with installation and profiles for Standard, Large and X-Large. Each must pass
RunnerMachineProfiles validation. Set PLATFORM_RUNNER_PILOT_CONFIG only on
the pilot API and controller, to an absolute regular JSON file with these keys.

| Key | Required value |
| --- | --- |
| version | runner.v1 |
| organization_id, installation | Exact current tenant and OIDC installation |
| revision | Positive integer. Increase when replacing policy. |
| model | Explicit internal model identifier. The admitted agent must have this model and runtime_provider sandbox_runner. |
| profiles_sha256 | SHA-256 of canonical JSON of the validated profiles using model_dump(by_alias=True). Use workflows.runner_pilot.fingerprint. |
| max_request_micros | Maximum reserved microdollars for one step, 1 through 10,000,000,000 |
| max_output_tokens | Integer 1 through 65,536 |
| broker_public_key | Trusted internal broker Ed25519 public key, 32 bytes as lowercase hex |
| inference_sha256 | fingerprint of the validated runner.internal_inference.Route model_dump() |
| artifact_retention_seconds | Optional. Set 60 through 2592000 to permit private workflow output transfer. Omission disables transfer. |

The configuration enables API registration. It does not qualify an image,
model, installation or network. Keep the legacy worker off this queue.
No model credentials, cluster tokens or signing keys belong in this file.

## Submission

Use a current personal operator session and optionally X-Department-ID.
An Idempotency-Key of 1 to 128 printable ASCII characters identifies one
request per user and tenant. Reuse the exact body after a lost response.
Omission makes a new submission. Conflicting key reuse is rejected.

* POST /api/v1/tasks accepts agent_id and prompt. Optional use_queue must
  be true. No resume, project, skill, mount or session parameters are allowed.
* POST /api/v1/workflows/{workflow_id}/execute and /playground accept a JSON
  object with a string input. The saved active workflow supplies the steps.
  Use settings with execution_backend sandbox_runner, runner_version 1 and an
  optional machine_size. Each step specifies key, agent_id, prompt_template
  and optional name and depends_on. The literal {{input}} expands to the
  caller's input. No previous result is interpolated. Extra features including
  connectors, scripts, conditions and shared workspaces reject
  admission. Do not strip required approval settings to migrate a workflow.
* GET /api/v1/tasks/{run_id} and /api/v1/workflows/executions/{execution_id}
  return scoped status. POST the corresponding /cancel path to revoke work.
  The submitter must retain current access. Unclaimed work without dispatch
  evidence can settle at zero. Claimed work retains its reservation and
  CANCELLING status until reconciled.

One database transaction checks current policy and department hierarchy,
reserves each step, writes tasks, execution and step rows, and creates the
root attempts in sandbox_runner_attempts. The RLS tables
sandbox_runner_submissions and sandbox_runner_queue retain scope, deduplication,
policy and identity hashes, immutable configuration references and dependencies.
Each attempt has a fresh private environment and domain with no inherited base.

## Private output transfer

An upstream model step can publish its signed text output for explicitly
named use inside the same execution. Declare both ends in the pinned definition.

```json
{
  "settings": {"execution_backend": "sandbox_runner", "runner_version": 1},
  "steps": [
    {"key": "draft", "agent_id": "writer", "prompt_template": "Draft {{input}}", "publish_artifact": true},
    {"key": "review", "agent_id": "reader", "prompt_template": "Review the draft",
     "depends_on": ["draft"], "artifact_inputs": ["draft"]}
  ]
}
```

Only distinct upstream producers qualify, up to eight per consumer.
An approval may separate the producer and consumer. Ordering alone transfers
nothing. Playground requests cannot publish or consume outputs. A workflow
cannot name another execution, a mount, a shared domain or a file path.

Upon verified release, successful settlement records a private
runner-outcome.v1 manifest in agent_artifact_manifests. Its data stays in
sandbox_runner_outcomes. No environment head or promotion is created.
The manifest binds the exact signed output, producer plan, audience, source
inventory and ancestor snapshots. Retention is measured from signed completion.
Expiry denies use and does not physically erase retained task history.
The controller rechecks each producer's scope, agent revision, input plan,
signature, completed state, retention and quarantine before consumption.
The receiving plan pins the snapshot and raw content digest. The guest treats
these bytes as untrusted JSON data in a user message, separate from system
instructions. Only directly selected text enters the model request.

## Personal DAG approvals

Use a separate step with key, optional name, optional agent_id metadata,
depends_on and params.dag_approval as in the [DAG approval guide](dag-approvals.md).
Omit prompt_template. The barrier creates no task, attempt or budget reservation.
The entire stage must join at the barrier and at least one model step must
follow it. Unrelated parallel branches, channel bindings, Playground barriers
and revisions without a matching authored snapshot are rejected at admission.
Every model step remains tool-free. Dependencies do not pass prior output to it.

The dashboard inbox uses GET /api/v1/workflows/dag-approvals with department_id,
view (pending or history), optional execution_id and an opaque after cursor.
It returns metadata for eligible reviewers only. Open a pending entry to fetch
its exact evidence. The controls require a matching digest on the selected row.
GET /api/v1/workflows/executions/{execution_id}/approvals/{step_key} requires
an eligible personal reviewer. It returns the approval policy, expiry, exact
completed output evidence and charges, subsequent user prompts, agents, model, pinned
configuration hashes and limits. Treat all output as untrusted text. The
response omits credentials and system instructions. Published or derived
private outputs are represented by digests and applicable snapshot identifiers.
Review authority grants no separate access to the private bytes or general run.
POST the same URL with
approved (JSON boolean) and the exact evidence_sha256 from that review.
Each account gets one vote. INDEPENDENT excludes the initiator and revision
author. CONTINUATION explicitly permits them if their effective role matches.

The RLS tables sandbox_runner_reviews and sandbox_runner_votes record
WAITING_APPROVAL and personal votes. Quorum claims the barrier and queues
eligible successors in one transaction. Each subsequent owner check verifies
the evidence and current quorum again. A rejection or timeout fails the run,
skips pending steps and releases their unused reservations. Controller queue
polling reaps up to 32 expired waits per poll. Cancellation closes waits.
Unavailable or stale decisions return 404. Channel delivery is disabled.

## Controller boundary and remaining gates

A trusted controller uses storage.runner_queue.claim_next with the installed
store and installation. Claim tokens remain private. Owner checks repeat
identity, policy, plan, model, budget and workflow checks. The provisioner's
prepare_pilot_input binds exactly the task and tool-free configuration to a
private audience and uses the existing prerequisite, encryption and read-back
checks. The engine-start receipt changes business status to RUNNING.

## One-shot inference

Build deploy/airgap/Dockerfile.runner with an approved digest-pinned Python
base offline. Qualify that image and pin its digest in the machine profile.
The standalone direct_worker.py --isolated-job process accepts one connection
on /tmp/pilot.sock in the private memory volume. Keep Pod egress denied.
The host must verify the exact attested Pod and container for the entire
exec session. Execute python3 -E -s -S -B /worker/isolated_inference.py
without a TTY. Send the previously authorized workload input as a four-byte
big-endian length followed by the exact opaque bytes. Read one newline-ended
canonical notice of at most 1024 bytes. Pass the bytes excluding the newline
to storage.runner_inference.infer with the recorded WorkloadInputClaim and
private owner token only after the monitor independently verifies engine
startup. Send ASCII 1 after durable success if the relay is still connected.
The notice alone grants no authority. Never log stdin or the broker response.

The broker requires an operator-supplied Ed25519 signer and absolute paths
to a PEM CA, client certificate and private key. Keep these outside the Job.
Route pins host, RFC1918 ip, port, ca_sha256 and client_sha256 over PEM file
bytes and server_sha256 over leaf DER. Configure max_input_tokens,
input_micros_per_million and output_micros_per_million. The private gateway
must enforce the input limit and billing terms before processing any prompt.
The broker checks worst-case cost against the reservation. It rebuilds a
tool-free POST /v1/chat/completions request from current server records, checks
the peer and commits IN_FLIGHT before sending. Require fixed Content-Length
JSON with one assistant message, exact model and integer usage totals.
Length truncation records a failed task. Ambiguous dispatch retains the
reservation. Reconcile UNKNOWN or stranded IN_FLIGHT before any new work.

The broker commits a signed outcome and revocation together. Protect the
tenant-scoped sandbox_runner_outcomes table and its backups as task content.
After independent release, storage.runner_inference.finalize_pending reads
the stored result and passes it to storage.runner_results.finalize. The signed
message uses the runner-inference-outcome/v1 domain, a zero byte and canonical
JSON. Settlement checks tenant, Job, execution, task, epochs, time, plan, model,
output digest and charge ceiling. It records the charge once and can enqueue
successors only after their dependencies complete. Release alone never supplies
a business result.

Use runner.pilot_controller.run_guest on the trusted controller with an
authenticated mTLS stream to the installation's private exec relay. The relay
must be bound to one attested Pod and container. For the workload proof use
the peer string sha256: followed by the lowercase SHA-256 of its leaf DER.
Use the same restricted installation for the starter, store and input broker.
Pair run_guest with runner.pilot_relay.forward. Supply the verified input
digest, the attester key and an independent current(claim, socket) check
against the original live exec session. Use a local Unix stream or a separate
pinned mTLS exec gateway. Never accept an endpoint or peer pin from a task.
The relay answers a 32-byte challenge bound to the exact signed workload
before the controller reserves WORKLOAD_STREAM_RESERVED and sends input.
The relay rechecks the session before forwarding input, notice and final
acknowledgment. A duplicate connection cannot reserve or cancel that attempt.
An interrupted reservation requires recovery. No stream replay is permitted.
The controller compares the authorized capsule with current input before
delivery and requires matching consumption and monitor evidence before inference.
A failed handoff fences the original owner. A lost acknowledgment after a
durable broker outcome cannot dispatch another inference. After cleanup call
release_and_settle. On restart use settle_released with the last returned
attempt ID as after until a page is empty, then restart the scan. Investigate
HELD entries separately. Recovery never invokes the provider.

The disposable PostgreSQL suite exercises real HTTP admission, cancellation,
queue claims, private assembly, replay and negative receipt cases. It does not
run a model, install a cluster controller, authorize a Job, prove successful
broker settlement or start the legacy RabbitMQ worker. The installation
controller still needs an attested exec bridge, live mTLS inference qualification,
cleanup and restart testing. Disposable tests cover initial barriers and
queue authorization. Signed test records exercise transfer and settlement
without observing a live Job. A live multi-stage run remains unqualified.

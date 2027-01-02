# Capability governance

GitLab draft publication requires both checkout and draft enablement. gitlab.open_pull_request is server-only and requires an explicit grant. Branch selectors apply to GitLab clone and draft workspace policies.

`store.capture_on_connection` maps and validates both capability policy layers
on an existing read transaction. Ordinary SQLite capture retains its own
transaction; repository script rechecks share a fresh transaction with current
identity, grants and budget through the existing capture port.

`github.run_repository_script` is an execution capability for an exact repository,
enforced on the isolated server path. It requires an explicit department grant and
has no model-callable tool. Existing inherited default GitHub grants omit it.

memory_access.py owns HTTP-independent declared task-source memory read policy.
visible_memory checks exact project, quarantine and every non-null source_task_id/
source_run_id through the supplied current resource-policy port. Backend memory
access re-exports the same helpers; runtime context uses them without inference or
HTTP identity input. See ../../docs/runtime-project-context.md for current bindings.

store.capture recognizes an explicit capture_capability_policies(org,department)
port. Inactive storage.PostgresPolicyView supplies same-cursor PostgreSQL capture;
SQLite keeps its existing path and temporal/default policy semantics. PostgreSQL
capture checks transaction tenant, locks organization→department→policy rows and
uses DB UTC clock/strict JSON. It is metadata capture, not a decision, dispatch
grant, new capability or startup wiring. GitLab remains absent from implemented
capability registry; callbacks must not bypass that gate. Source cases not run.

The opt-in storage PostgresPolicyView now reuses governance.validation.validate_document unchanged for concrete same-cursor current-personal configuration edits. Organization-admin/department-manager restriction-only semantics, exact capability/resource selectors and branch constraints are shared with SQLite. This does not wire governance.policy.decide to an active PostgreSQL runtime or authorize artifacts/effects. Contract: ../../docs/architecture/ai-52-current-postgres-authority.md. Source review only; no tests/imports/runtime verification.

## AI-53 offline sandbox policy foundation

`sandbox_profile.py` owns strict frozen SandboxProfile/SandboxAttempt v1 contracts.
Profiles are server/operator owned, digest pinned, bounded and fingerprinted with
canonical JSON SHA-256; no approved defaults or HTTP/workflow fields are added.
`sandbox_manifests.py::build_sandbox_bundle` revalidates models and exact fingerprint
binding, then returns a per-tenant/attempt Namespace, token-free ServiceAccount,
deny-all ingress/egress NetworkPolicy, one-Pod ResourceQuota and bounded single Job.
No caller PodSpec, command, credential, persistent/host mount or network extension
is accepted. This is offline source only, with no active execution import/apply
path, cluster admission controller or claim of VM runtime verification. AI-51
decisions and cluster enforcement remain gates. Exact controls, limitations and
implementation sequence: [AI-53 design](../../docs/architecture/ai-53-sandbox-isolation.md).
No tests/imports/build/cluster or other runtime verification was performed.
Reviewed VM runtime CPU/memory overhead is a required profile field and included
in namespace quota without enlarging container limits. Actual RuntimeClass
overhead equality remains a mandatory pre-dispatch deployment check.

`sandbox-network-admission.yaml` supplies an explicit installer-owned
`admissionregistration.k8s.io/v1` policy and binding. The policy denies
`NetworkPolicy` CREATE and UPDATE (including PATCH) in namespaces matching
`^sbx-[0-9a-f]{24}-[0-9a-f]{32}$` unless the object is named `deny-all`,
selects every Pod, declares Ingress and Egress and has no traffic rules.
It matches the request namespace independently of object and namespace labels.
DELETE requires an additional resource-name scoped RBAC verb, `retire`, on the
exact NetworkPolicy. The trusted namespace controller can also remove policies
after a Namespace is terminating. The companion namespace admission policy
requires `retire` on the exact Namespace before DELETE. Installation must
grant both permissions only to the trusted cleanup principal. Its journal
still requires independent termination evidence and exact UID-bound removal. See [AI-53 network admission](../../docs/architecture/ai-53-sandbox-isolation.md#runner-networkpolicy-admission).

`sandbox-job-admission.yaml` supplies a separate installer-owned Kubernetes
policy and binding. Job CREATE and UPDATE in a reserved Runner namespace require
name `agent`, a matching namespace UID, and exact plan, profile and absolute
deadline annotations from the namespace observed by admission. Missing or
different bindings are forbidden. On CREATE the policy requires the server-set
creation timestamp plus `activeDeadlineSeconds` (1–3600) to fit the bound
deadline. UPDATE can shorten the duration and must keep the effective suspend
state. Actual workload termination, runtime profile and durable authority
remain separate gates.

`sandbox-pod-admission.yaml` checks Pod CREATE in reserved attempt namespaces.
The API-assigned creation timestamp must precede the immutable deadline. The
Pod annotations must match the namespace UID and the namespace's plan, profile
and deadline. The Job policy enforces the same bindings in the Pod template at
CREATE and UPDATE. Each Pod carries an immutable activeDeadlineSeconds cap
from the approved profile, and Job duration can be shortened to fit the
remaining absolute attempt lifetime. Pod CREATE requires an immutable single
controller owner for Job agent, and the authenticated Job controller or
installation-authorized launch principal. A native create grant is insufficient.

`sandbox-pod-isolation-admission.yaml` adds Pod CREATE/UPDATE validation and
denies the ephemeral-container subresource in reserved namespaces. It requires
the token-free Linux baseline, a single pinned agent image, its unmodified
entrypoint and HOME environment, restricted container security settings, and
only memory scratch at `/tmp`. Regular Pod updates cannot swap the image.
Pod creation requires the default scheduler and rejects a caller-selected node.
This policy does not select an installation-approved profile or RuntimeClass.
The companion `runner.profile_admission` renderer selects these from an
installation's validated machine profiles. It reuses the sandbox manifest's
CPU, memory and ephemeral-storage bounds.

`sandbox-namespace-admission.yaml` preserves the presence and value of Runner
plan, profile and deadline annotations, Runner identity labels, and Kubernetes
Pod Security labels after Namespace creation. It covers UPDATE on the Namespace,
status and finalize resources for reserved attempt names. Unrelated metadata
updates and normal Namespace deletion are available to their authorized callers.


AI-16 introduces one shared provider-neutral policy evaluator. Exact HTTP/models,
storage, role and compatibility contracts: [capability policy v1](../../docs/architecture/capability-policy-v1.md).

- models.py: strict version1 policy/update/decision contracts, bounded exact selectors.
- registry.py: trusted immutable capability descriptors wrapping implemented adapters;
  unknown metadata cannot register execution. Unsupported roadmap operations stay blocked.
- store.py: additive SQLite policy/history, transactional compare-and-swap, atomic
  organization/department execution snapshots; revision0 means virtual inherit.
  Current policy and history reads validate stored documents and return schema
  defaults for omitted optional selectors and validity bounds.
- validation.py: personal current admin writes; department managers append restrictions
  only, validated against locked current policy; exact configured tenant resources.
- policy.py: legacy/current/frozen/identity/agent/workflow/budget intersection;
  deny wins, approval never grants. Missing context cannot evade restrictions.
- enforcement.py: actual execution admission, persisted workflow/revision/context;
  approval_path is internal-only and existing merge authorization remains mandatory.
- catalog.py: per-operation/resource/agent authoring projection; never an execution grant.

No FE, provider discovery, channel trust, callbacks, arbitrary registry installs or
generic approval continuation is introduced. Branch constraints apply only to
workspace clone/open-PR; missing branch discovery is conservative. Every owned source
must stay <=500 lines. Tests use the isolated real-HTTP API audit with external network,
subprocess and runtime disabled; no local worker/agent/model verification is authorized.

## AI-18 exact algebra
Authoritative semantics: ../../docs/architecture/p01-policy-algebra.md; exact models/API/storage: ../../docs/architecture/p01-governance-api.md. Order is denied < requires_approval < allowed; default-deny needs a matching allow, deny overrides, and every current/captured layer intersects. Captured rule times use captured_at; current times are freshly captured. Missing selectors cannot evade restrictions. Generic decide is explanatory and does not replace declared step scopes/lifetime/adapter/approval/receipt checks. Never expose approval_path or server-owned snapshots/identity as client authority. The guide documents existing source, not a new runtime prompt or generic approval continuation.

## AI-19 descriptor dependencies and effects
registry.public adds requires_capabilities from trusted operation_requirements; new GitHub comment/review effects are write. policy.decide recursively intersects required narrower reads using the same subject/resource/current/frozen gates and returns DEPENDENT_CAPABILITY_DENIED when needed. Existing explicit aggregate grants require reviewed read dependencies; no grant is backfilled. See ../../docs/github-pr-governance.md.

The Workflow Chat catalog exposes conditional GitHub comment/review capabilities only as exact_approval_tools. Catalog availability never authorizes a runtime call.

## Review: memory-backed scratch relation
SandboxProfile requires scratch_mib < memory_mib, including boundary revalidation.
This is configuration headroom, not an OOM guarantee; VM runtime overhead fields
and quota accounting remain intact. No cluster or runtime verification performed.

## AI-51 deployment declarations

`deployment_profile.py` owns strict frozen DeploymentProfile/ServicePlacement v1.
Modes are customer_hosted and vendor_hosted_dedicated; connectivity is connected
or air_gapped. Production declaration requires postgresql and approved_artifacts.
Nine service categories cover execution/policy/inference/MCP/secrets/artifacts,
execution logs/security audit/backups. Each placement binds a registry resource ID
and customer/vendor/external boundary. Exact egress categories match remote
placements; execution/policy/secrets stay local. Customer-hosted forbids remote
customer-data services; Air-Gap also disables vendor management. Management fields
are only installation_version/update_available/health_code, unique and absent when
disabled. Fingerprinting revalidates, canonicalizes inventory order and hashes all
fields; it is not approval or residency evidence. No registry, API, runtime wiring,
network enforcement or PostgreSQL migration is added. Full decisions and AI-52/55
ownership: ../../docs/architecture/ai-51-deployment-contract.md. Test source added;
no runtime verification performed.
## File context primitives
context_references.py preserves existing memory/task/project reference fingerprints. context_files.py bounds reads to 1 MiB strict UTF-8, rejects NUL, noncanonical relative paths, links and non-regular objects, and verifies descriptor/component identities before returning text. References contain project ID, relative path, root device/inode, project fingerprint and SHA-256 of exact bytes. file_current reopens and compares the strict reference. Documentation discovery inspects at most256 docs entries and returns at most5 regular Markdown children plus four named root docs. This is server-local evidence, not durable replay authority.
mcp.read_resource is a read capability with resource type `resource`. The
deployment profile supplies the exact resource inventory. Department access
requires an explicit `read_resource` grant, and frozen/current policies and agent
restrictions still apply to each resource. Workflow metadata cannot add capabilities.
Interactive GitHub PR input evaluates the saved execution policy and the
current policy for `github.get_pull_request`, using the initiator, agent,
workflow and configured repository. An approval result blocks automatic input.

GitHub capability admission in App mode requires an exact repository in both
the approved connector resources and organization-owned deployment profile.
App credentials do not grant platform capabilities or satisfy approvals.

The GitLab checkout flag exposes the server-only `gitlab.clone_repository`
and `gitlab.run_repository_script` capabilities. They require explicit
department grants and current and captured policy for the configured namespace.


Pod deadline bindings are immutable on UPDATE. Pod isolation requires matching UID/GID and RuntimeDefault seccomp at Pod level and rejects supplemental groups, fsGroup, sysctls, SELinux/AppArmor overrides, resource claims, host aliases and image pull secrets. Cluster policy installation and actual admission remain verification gates.

# AI-60 pilot network and build controls

Use this chart only with the locked Cilium deployment and verified default-deny
enforcement. The client owns cluster DNS, node firewalls, the registry, ingress TLS,
PKI, routing, Pod security, host monitoring and all internal service endpoints.

| Source | Allowed destination | Enforcement |
|---|---|---|
| Browser | Same-origin API and dashboard, top-level redirect to internal IdP | Same-origin asset and connection CSP, no referrer, client firewall |
| Ingress | API and dashboard service ports | Controller labels and namespace must match the installed ingress |
| Dashboard Pod | None | Static assets, no DNS, API proxy or package fetch |
| API Pod | PostgreSQL 5432, RabbitMQ 5671, internal IdP token endpoint | One private IPv4 /32 per target, TLS verification |
| Worker Pod | PostgreSQL 5432 and RabbitMQ 5671 | Same database and broker limits, no IdP route |
| Attempt | None in the tool-free baseline | VM isolation, attempt policies and independent termination evidence |
| Node | Reviewed internal infrastructure and internal image registry only | Separate operator controls and packet capture |

In site values use distinct fully qualified databaseHost and rabbitmqHost with
one private /32 each in databaseCidrs and rabbitmqCidrs. Kubernetes hostAliases
give those names their approved addresses without Pod DNS. Keep the PostgreSQL
DSN host and AMQPS URL consistent with the mounted CA and inventory. Set
sslmode=verify-full and gssencmode=disable. Do not use service or hostaddr
overrides. Use [installation OIDC](installation-oidc.md) for the API profile.
No broad rules are provided for Git, model dispatch or MCP. Those integrations
remain unavailable until separately governed paths are qualified.

The chart cannot secure the host, enforce browser navigation, exclude other
additive policies, or establish how the CNI handles service NAT, host-network
traffic, node-local DNS and metadata. Check those in the actual installation.
Deny IPv6 and alternate DNS paths where unsupported. Do not enable telemetry,
update checks, package mirrors, licenses or public inference on runtime networks.

## Offline builds

Use the dedicated [backend](../deploy/airgap/Dockerfile.backend) and
[dashboard](../deploy/airgap/Dockerfile.dashboard) recipes from a clean source
export. Connected development Dockerfiles use public package sources and are
outside this profile. The build operator must pin BACKEND_BASE, NODE_BASE and
WEB_BASE by digest at an approved internal registry. Review base provenance,
entrypoints, inherited environment and SBOM. BACKEND_BASE includes the locked
Python environment, psycopg2, Git and libpq. NODE_BASE includes the npm cache
matching the lockfile. Mirror and verify these before isolation. Build with
network disabled, using api and worker targets separately. Reject missing cached
packages, untrusted base layers, dependency mismatches and unapproved traffic.
Runtime CSP, network policies and offline flags supplement node enforcement.

## Signed observations

In proof/network_capture.json include the locked cilium version and a flows map
from [expected_flows](../deploy/airgap/network_evidence.py) for the rendered
values. For each case retain a distinct sanitized evidence segment and report
its trace_sha256, positive integer samples count and observed outcome. Verify
positive TLS handshakes separately from denied probes. Capture node startup,
steady operation, failures and upgrade, including package and registry traffic.
Run negative cases only in a dedicated, authorized installation with controlled
test destinations. Customer reviewers independently compare the signed report
with original captures. Unit fixtures and Helm rendering do not prove enforcement.

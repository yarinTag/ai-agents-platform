# Closed installation decisions, 2027-01-01

Scope is the integration reviewed at 9767201 plus the deployment guards here. These are
negative feasibility decisions for this build. No provider, operator login, dedicated
customer MCP or Job was exercised. A later version needs a new decision.

| Ticket and build | Model, account and network evidence | Closed decision |
|---|---|---|
| AI-70 Claude Code SDK 0.2.177, CLI 2.1.317 | The hosted worker brokers Anthropic Messages at api.anthropic.com. Service credentials remain with the broker. [Gateway configuration](https://code.claude.com/docs/en/gateways) does not establish that every update, telemetry, authentication and licensing dependency is internal. | Unavailable for every model. No accepted internal route or offline entitlement. |
| AI-71 Codex CLI, unpinned | The current harness uses legacy quiet and approval flags. [CLI options](https://developers.openai.com/codex/cli/reference/) include local OSS providers. No approved build binds one to a particular internal model, service identity and license. | Unavailable for every model. No verified image or process termination evidence. |
| AI-72 Cursor Agent, unpinned | The harness selects print, JSON and workspace flags. [Cursor security FAQ](https://trust.cursor.com/faq) describes Cursor infrastructure in the AI request path. Hosting the CLI locally leaves prompt, code, inference and result residency unproven. | Unavailable for every model. No offline authentication, retention or license evidence. A managed service requires a separate product profile. |

Official references reviewed on the date above. Claude restricts setting sources,
MCP and tool permissions. Its private resume checkpoint and broker usage ledger do
not attest to offline execution. For Codex, [noninteractive execution](https://developers.openai.com/codex/noninteractive/)
requires a reviewed mapping from exec JSONL thread, turn, item and error events to
task progress, final answer, usage and failure. Cursor JSON needs equivalent
validation. Neither harness proves read-only tool enforcement or safe resume.

Before reopening any row, pin the binary and image, verify unattended entitlement
and internal inference, and start with a clean home. Audit repository instructions,
config, hooks, downloads, telemetry and credential persistence. Restore only approved
session data. Keep provider keys at the broker. On a dedicated repository with
internet denied, measure every connection, tool call and charge, validate output
and prove cancellation revokes future access and terminates the whole Job and relay.
Require independent publication approval before writes.

PLATFORM_CONNECTIVITY defaults to connected for legacy installations. The pilot
chart sets air_gapped for API and worker. Unknown modes fail closed. The catalog
returns configured=false and a reason, and runtime admission refuses fallback.
Built-in external Direct API routes are also unavailable. This check cannot replace
network enforcement or qualify an internal model.

## AI-77 private MCP

Use existing operator-managed peering or VPN with a dedicated HTTPS service.
An outbound relay would require another authenticated queue, reconnect protocol,
replay rules and tenant isolation. No relay, arbitrary tunnel, shell or firewall
mutation is provided. The chart grants no private MCP route by default.

| Placement | Arguments and tool results | Prompts, inference, history and logs |
|---|---|---|
| customer_hosted | Approved local MCP and local data plane | Keep all processing and storage inside the approved boundary. Air-gap forbids vendor routes. |
| vendor_hosted_dedicated | Fixed recipe arguments reach customer MCP. Results leave the customer over mTLS. | Vendor data plane may include results in prompts, inference, saved task history and diagnostics. Require explicit disclosure, retention review and approved_result_egress=true. |

This is a required flow, pending observation. The operator must separately restrict
inference, logs and backups and approve every destination. Configure
PLATFORM_INSTALLATION_ID and a deployment-owned private_link in the MCP profile.
Bind enabled, installation_id, placement, approved_result_egress (false for local),
address, port, peer_pem (one server leaf), client_cert_file, client_key_file and
client_sha256 (hex digest over PEM bytes). Use protected absolute files and a
clientAuth certificate with a single URI SAN of urn:agents:mcp:INSTALLATION:DIGEST,
where DIGEST is SHA-256 of UTF-8 organization ID, NUL and connector ID.
The server must independently enforce this mapping and reject revoked credentials.
Require allow_private_endpoint, one exact DNS destination and matching server name.
No redirects or proxy inheritance. Disable the route, revoke the old identity at
the peer, replace pins and files, reapprove the profile and reconnect for rotation.

Each new request rechecks authority. Eight concurrent private reads per process,
30 seconds per session and bounded tool results limit load. Disconnects fail the
read. Only a new authorized read may start a fresh session. No write replay.
Review scoped tool audit records without copying secrets or payloads into network
logs. The isolated TLS handshake tests cover certificate and scope controls.
Before enabling a route, compare the table to packet, storage and audit evidence
on an authorized dedicated server including revocation under load and two tenants.

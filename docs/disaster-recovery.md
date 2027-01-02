# Credential and state recovery

[AI-69 recovery and support](../docs/installation-recovery-and-support.md)
covers scoped diagnostics, restored installation epochs and Runner admission holds.

Use this guide with the [operations runbook](operations-runbook.md).

1. Scope the incident by organization, connector, account, binding and time window. Pause affected ingress or channel actions. Preserve a consistent database backup and relevant receipt metadata in restricted storage.
2. If a person was compromised, revoke the affected provider link and remove or suspend the platform access that granted authority. If a bot or grant was compromised, disable the affected channel uses or revoke the exact department grant. Verify current authority and review outstanding and already-claimed decisions separately.
3. Assign owners for provider rotation, platform updates and restoration. Rotate during the same containment window so active receivers and senders have consistent credentials.

| Provider | Provider boundary | Platform boundary |
| --- | --- | --- |
| Telegram | Replace an exposed bot credential through the authorized bot owner. Configure the intended receiver URL, secret and required events for the connector mode. | Update the exact bot connector and rotate its webhook proof secret through the audited identity-secret endpoint. Verify account and ingress mode. Review existing links and cards issued under the old configuration. |
| Slack | Replace the exposed signing secret or installation credential through the app owner. Check Events API subscriptions and any linking slash-command endpoint. | Update the exact connector and rotate signing configuration with the expected workspace and app IDs. Verify the signed handshake and a new allowed event separately. Interactive Slack approval cards remain unsupported. |
| GitHub | Revoke the exposed credential and issue a replacement scoped to required repositories and operations. | Update the exact connector and recheck repository and department grants. Verify an authorized read before restoring writes. Reconcile pending receipts and refresh review evidence and approvals before new merge attempts. |

Proof rotation invalidates outstanding challenges. Existing links require separate review. Re-linking cannot restore the exact Telegram link tied to a consumed final claim. See [identity recovery](identity-proof-runbook.md), [webhook setup](webhook-ingress.md) and [GitHub governance](github-pr-governance.md).

## Restore a backup

1. Fence all affected writers and validate the backup against the deployment version. Identify its cutoff relative to provider deliveries, dispatches and approval claims.
2. Compare provider effects against surviving receipts. A backup taken before a side effect cannot establish that replay is safe. Keep workers isolated while reconciling unclear outcomes.
3. Reapply required revocations and rotations through authorized admin controls. Restore one database and receiver, then follow a newly authorized event to its run before reopening the remaining routes.

### Isolated PostgreSQL backup acceptance

The required PostgreSQL CI job uses `test_postgres_backup_recovery.py` to
exercise native pg_dump and pg_restore on a single disposable staged
operational schema, with separate v4 and v5 workflow-history cases. It stores the custom-format archive as AES-256-GCM
ciphertext, bound to its namespace and source snapshot digest. The backup key
and the fixture provider credential key are separately generated for the test.
An incorrect backup key, source-snapshot associated data or credential key
fails authentication.

The restore is into a distinct, randomly named database before the restricted
application role verifies the exact imported rows, durable STAGED cutover
decision, tenant RLS and all three replay-hold layers. The original SQLite
source remains frozen throughout the exercise. The backup acceptance passed
without skips in the PostgreSQL CI at `5db3370`.
[PostgreSQL CI report](https://github.com/yarinTag/ai-agents-platform/actions/runs/50422354480)

The v5 acceptance additionally reads an exact, redacted tool-output page and
saved evaluation score using a current authorized personal member from the
restored database, and verifies denial for an unrelated organization. Its
retained raw archive data stays under the same immutable recovery holds.

No restored authority is
activated. Deployment-specific key custody, recovery epochs and reconciliation
of effects after the backup cutoff remain part of the real recovery procedure.
Provider rotation and operational recovery require the designated deployment exercise.

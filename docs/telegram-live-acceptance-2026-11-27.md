# Telegram combined live acceptance — 2026-11-27

## Scope and authorization
The user explicitly approved persistent identity-proof configuration and polling on the existing dedicated Telegram bot, followed by one exact-group, approval-only test. Existing bot token and destinations were retained. Normal polling may receive other bot-chat updates; unrelated content was not displayed. No global trigger worker was enabled by the test.

## Observed result
The user sent the agreed test command in the dedicated test group. Normal polling staged the event; exact-event trigger processing admitted one execution. A competing polling lock was respected rather than bypassed.

- The exact saved workflow revision and staged event were verified. The execution reached **COMPLETED**.
- The approval gate reached **CLAIMED** after continuation.
- Policy: **INDEPENDENT**, one ORG_ADMIN vote. The linked administrator differed from the temporary initiator and saved revision author.
- Telegram approval message: **51** in the test approval chat; durable delivery **DELIVERED**, original-message render **APPROVED**.
- Exactly one dispatch, execution, approval vote and provider callback receipt were verified. The gate step completed with no task-run ID.
- Model tasks/tokens: **0**; recorded cost **USD 0**. No GitHub or other workflow action followed the gate.

Read-only acceptance assertions inspected actual SQLite records after the callback and continuation. Historical contract/race/replay suites remain separate evidence; this single live run does not claim an additional concurrent-provider or restart stress test.

## Reported refusal
The user reported a refusal notification after pressing Approve. The retained callback/vote proves that an approval from the linked account was accepted, the execution completed and the original card was updated. The cause of the reported refusal was not established; it must not be described as a proven double-click or an unsuccessful approval. Preserve this UX observation in release notes rather than treating the backend success as proof of every displayed acknowledgment.

## Cleanup and retained configuration
Verified cleanup: test workflow inactive, temporary principal INACTIVE, all test-binding use flags disabled, and exact pre-test connector configuration restored. That pre-test baseline includes the newly user-approved persistent proof secret and polling mode. Test history remains. Secrets and passwords are excluded from this report.

Private assertion and cleanup records were retained locally.

## Release decision
AI-47 is Done only for approved Chrome scope. Slack and Firefox remain separately deferred. This record supplies the previously missing combined Telegram journey. After being informed of the successful immutable decision and the unexplained refusal notification, the user explicitly accepted closure and will report any subsequent bug. The notification observation remains documented; no fix or established root cause is claimed. AI-49 acceptance and AI-48/AI-12 release sign-off are approved for this scope. AI-52/53/55/56 remain incomplete and are outside this acceptance.

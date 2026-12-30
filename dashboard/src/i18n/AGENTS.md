# AGENTS.md - Internationalization (i18n) Engine

`resourceLocks.ts` provides paired English and Hebrew labels for resource-lock
diagnostics, ownership states, clean retirement, and signed interruption
reconciliation modals.

`workflowRun.ts` provides English and Hebrew labels for saved tool output paging, retry, and storage truncation.
It localizes observed reasoning block time and reasoning delta delivery span.
`workflowChat.ts` localizes deterministic script retry and optional-failure
help. `workflowRun.ts` labels the confirmed script exit code.

`repositoryBrowser.ts` localizes the branch discovery retry action in English
and Hebrew.
`workflowChat.ts` localizes the workflow skills and workspace section heading.

Workflow Logs uses the English and Hebrew attempt ordinal from `workflowRun.ts`.

`workflowRun.ts` supplies the localized connection and access status used
by the shared runtime timeline in Mini-Chat.

English and Hebrew tool cards share localized execution state,
parameter, output and truncation labels.

`workflowRun.ts` defines English and Hebrew labels for conditional dependencies,
conditional steps and skipped steps.

`workflowSettings.ts` includes English and Hebrew schedule controls, UTC display
labels, and the four scheduler dispositions.

`workflowRun.ts` owns the English and Hebrew tool activity labels and the hint
that the selected active execution updates automatically.
The same dictionary supplies the earlier-event toggle, loading, stale-history
message and page-navigation labels.
`workflowChat.ts` supplies the visual builder's retry, delay, optional failure
and scope-conflict labels in English and Hebrew.
It also translates model response, generation phase and assistant message labels.
It supplies the live assistant preview, file change and diff truncation labels.
The dictionary also supplies the run graph's stage, revision and status labels.
It supplies queued cancellation, active stop and revision-specific local rerun copy.

English/Hebrew customWorkflowPlaceholder examples use example-org/example-repo.
No example embeds a developer identity or implies a configured execution target.

AI-47: dagApprovals.readOnlyDecision and voteAlreadyRecorded explain current
pending approval read-only states in English and Hebrew, using the server-owned
can_decide and my_vote fields; no client-side role assumption grants a vote.

## 1. Overview & Directory Mission
The `src/i18n/` directory provides type-safe, lightweight internationalization for the AI Agents Platform Dashboard. It is built natively without third-party runtime bloat, supporting English as the default primary language while providing complete infrastructure and dictionaries for bidirectional RTL Hebrew localization.

---

## 2. Architecture & File Structure

```
dashboard/src/i18n/
├── AGENTS.md            # This documentation file
├── I18nContext.tsx      # Context provider, state management, and useTranslation hook
├── index.ts             # Public barrel export
└── locales/
    ├── en.ts            # Canonical English translation dictionary (default)
    └── he.ts            # Complete Hebrew translation dictionary (RTL)
```

---

## 3. Core Capabilities & Mechanics

### 3.1 English Default UI Invariant
* **Invariant**: The application MUST default to `'en'` (English).
* The active locale is persisted in `localStorage` under key `'i18n_locale'`. If no saved preference exists, it strictly resolves to `'en'`.
* **Zero Hardcoded Hebrew in Components**: Developers and agents must NEVER write raw Hebrew text strings directly in JSX elements. All copy must be defined in English in the JSX or referenced via `t('key')`.

### 3.2 Type-Safe Translation Dictionary Contract
* The TypeScript type `TranslationDictionary` is derived directly from [`src/i18n/locales/en.ts`](locales/en.ts):
  ```typescript
  export type TranslationDictionary = typeof en;
  ```
* [`src/i18n/locales/he.ts`](locales/he.ts) implements `TranslationDictionary`, ensuring full 1:1 key parity at compile time.

### 3.3 Safe Key Resolution & Interpolation
* The `t()` function safely navigates nested objects using dot notation (e.g. `t('org.departments')` or `t('common.save')`).
* If a key is missing in Hebrew, it automatically falls back to the English dictionary before falling back to an optional fallback string or the raw key.
* Parameter interpolation replaces `{paramName}` tokens:
  ```typescript
  t('org.memberCount', { count: 5 }); // Returns "5 Members"
  ```

### 3.4 Bidirectional Layout (LTR / RTL)
* `I18nContext` provides:
  * `locale`: `'en' | 'he'`
  * `setLocale`: `(locale: Locale) => void`
  * `dir`: `'ltr' | 'rtl'`
  * `isRtl`: `boolean`
* When switching to `'he'`, document `dir` is updated and Ant Design adjusts layout direction accordingly.

---

## 4. Usage Pattern

```tsx
import React from 'react';
import { useTranslation } from '../i18n';

export const MyComponent: React.FC = () => {
  const { t, locale, setLocale, isRtl } = useTranslation();

  return (
    <div>
      <h2>{t('common.dashboard')}</h2>
      <button onClick={() => setLocale(locale === 'en' ? 'he' : 'en')}>
        {t('common.switchLang')}
      </button>
    </div>
  );
};
```

---

## 5. 🔄 Mandatory UI `AGENTS.md` Synchronization Rule

### Feature availability copy

Both dictionaries define `featureAvailability`: unavailable, renderFailure, navigationAvailable, retry, checking, reportUnavailable, degraded, configureLater. Route error/capability panels and optional runtime setup use these keys. The availability-report warning explains that its failure does not prevent trying the view; no raw exception text is rendered. `configureLater` allows dismissing first-run runtime selection so unavailable providers do not prevent unrelated administration. No change to locale persistence, fallback lookup or document RTL handling is introduced.

> [!IMPORTANT]
> **Every time any file in `src/i18n/` is added, modified, or refactored, the developer/agent MUST update this file (`src/i18n/AGENTS.md`) as part of the same task.**
>
> Mandatory Rules:
> 1. When adding a new string to [`locales/en.ts`](locales/en.ts), you MUST simultaneously add the corresponding Hebrew translation to [`locales/he.ts`](locales/he.ts).
> 2. NEVER introduce hardcoded Hebrew strings into UI components or pages.
> 3. Document any new translation domains or context helper utilities in this file.

## Runtime setup copy
`runtimeSetup.ts` exports `useRuntimeSetupText` and aligned typed English/Hebrew setup dictionaries for Direct API provider selection, API key configuration, multi-provider model enabling (`enableModels`), and per-provider default model selection. The `assistant.*` dictionary section in `en.ts` and `he.ts` was removed on 2026-10-31 alongside Workflow Assistant.

## Friendly workflow chat copy
workflowChat.ts exports useWorkflowChatText with aligned typed English/Hebrew domain dictionaries. It covers Create with AI, example prompts, conversation/preview, configured-model/runtime settings, resource categories/missing access, generation/stop/retry and inactive creation. It reads the existing locale context and does not modify the large legacy dictionaries or locale persistence.

Workflow chat EN/HE also distinguishes connection loss, server timeout and HTTP status errors. Successful reconnects clear transient banners without clearing real model errors.

workflowRun.ts adds aligned EN/HE copy for explicit local/queued execution, restart durability limits, queue outages and structured capability errors. It uses the existing locale context.

workflowChat.ts adds typed EN/HE available/unavailable resource status labels; backend identifiers and runtime policy errors remain server data.

workflowRun EN/HE adds the separate optional-delivery warning label for execution inspection/logs.

`connectorResources.ts` owns English/Hebrew chat-ID discovery labels, target input guidance and invalid delivery-target validation messages.

connectorResources also supplies Find chats, Send test message, Check connection and save-before-testing guidance in English/Hebrew.

workflowChat supplies the plugin-skills resource label in English/Hebrew.

workflowChat includes Workflow Skills and inheritance/direct-action guidance in English/Hebrew, shared by the builder and AI preview.

workflowChat plannedRunner describes dedicated workflow runner provisioning on confirmation in English/Hebrew.

## Workflow settings copy
`workflowSettings.ts` exports `useWorkflowSettingsText`, the `WorkflowSettingsText` type, and `formatWorkflowSettingsText(template, params)` for `{name}`-style placeholders. It holds typed English/Hebrew dictionaries (Hebrew is `typeof en`, so keys stay in parity) for the Workflows **Settings** action, the settings drawer (model/tiers/catalog, machine size, network allowlist, save/409 conflict/validation/permission messages, read-only and invalid-settings notices) and the secrets section (table, add/replace form, name/value/ARN validation, 503 storage-not-configured). It reads the existing locale context; the legacy `en.ts`/`he.ts` dictionaries are unchanged. Server-provided details (validation text, tier/model names) are shown as returned.


workflowChat.ts adds matching EN/HE workspace, draftPr and readWorkspace labels for typed repository workspace previews and permission catalog display. No locale-state changes or runtime verification.


workflowChat EN/HE adds executionMode, connectorMode, workspaceConnector, workspaceRef, workspacePrTitle, workspacePermissionHint, workspaceCatalogError, workspaceIsolation and workspaceSetupRequired for manual workspace editing and readiness warnings. No tests or build performed.


workflowChat EN/HE adds notifyEachStep, notifyStartComplete, notifyCompletion and notifyNone labels, shared by Channel Binding mode selection and AI preview. No locale changes or runtime checks.


Notification cadence labels simplified in matching EN/HE: Every step / בכל שלב; Start and finish / בתחילה ובסיום; Finish only / בסיום בלבד; Off / כבוי. Shared labels also update AI preview. No runtime checks performed.

RuntimeSetup EN/HE copy now describes encrypted organization-owned provider keys without global/environment fallback and adds adminOnly, revoke, revokeConfirm. No runtime checks performed.

workflowSettings.ts adds EN/HE backendSection/backendHelp/backendPending/backendBlocked/backendBlockedHelp for the execution-engine control and explicit pending-runtime warning. No build/typecheck/UI execution.

workflowSettings adds EN/HE backendSetupNeeded and updates backendBlockedHelp to distinguish server configuration from unsupported engines and describe the read-only SDK limit. No runtime checks.

runtimeSetup.ts adds matched EN/HE messageThreads/messageThreadsHelp labels describing opt-in, unchanged token prices, temporary provider retention and ZDR/HIPAA incompatibility. No runtime verification performed.

## Organization Workflows Canvas copy (2026-11-03)
`orgWorkflowsCanvas.ts` exports `useOrgWorkflowsCanvasText` and `OrgWorkflowsCanvasText` with aligned English (`en`) and Hebrew (`he`) translations for the Organization & Department Workflows Canvas tab, filters, topology legend, triggers, expandable DAG stages, external resource/channel connections, and the workflow inspector drawer.

workflowChat.noDepartments EN/HE now explains department membership rather than a manager-only workflow creation permission. No local runtime verification performed.


workflowApproval.ts supplies matched EN/HE human decision labels, merge authorization/expiry/unknown-outcome copy. workflowChat adds humanApproval/mergeAfterApproval preview labels.

## AI-17 governance localization
governance.ts exports useGovernanceText/GovernanceText with paired typed English/Hebrew policy/access/role, rule effect, revision/history, review, 409 and readiness strings. New governance components use locale ConfigProvider direction; canonical IDs remain LTR. Existing large locale dictionaries and locale persistence remain unchanged.

## AI-20 PR scopes and evidence
AI-20: prGovernance.ts exports usePrGovernanceText with paired typed EN/HE requirements, evidence, receipt/status and actionable blocker/reconciliation copy. Shared PR views use document direction and bdi dir=ltr for canonical identifiers/SHAs; fixed GitHub links never depend on translated labels. Existing approval copy/locale persistence unchanged.

PR diff copy distinguishes immutable SHA comparisons from a current, mutable PR diff in both languages.

Checks-only diagnostics preserve files_included=false and explicitly remain incomplete approval proof even when their CI facts pass; the UI never displays a full-review readiness badge for that result. API contracts assert this field survives the safe projection.

channelBindings.ts owns the English and Hebrew Channels tab, provider status, flag labels, empty/error states and action copy. The panel uses ConfigProvider direction and isolates channel IDs with bdi.

The Channels copy includes a localized MCP setup hint and runtime availability badges.

The Channels table localizes the Channel heading separately from the Channel ID picker.

AI-29 channelIngress.ts provides paired English/Hebrew labels for readiness, recent events, failures and the local configuration check. The view uses locale-aware date/number formatting, Ant Design direction and LTR endpoint isolation.

externalIdentities.ts owns English and Hebrew account linking, provider instructions, scope and expiry errors, verification and revocation copy. The panel uses RTL direction and isolates provider account IDs and commands with bdi.

channelTriggers.ts owns English and Hebrew trigger editor labels, matcher constraints and preview feedback.

dagApprovals.ts owns English and Hebrew inbox, evidence and paused-step labels.

The approval locale module also supplies visual policy editor labels and conversion guidance.

English and Hebrew locales use the same ConduitCross product name.
workflowChat includes an English and Hebrew label for the expandable generation diagnostics.

workflowRun.ts provides the English and Hebrew label for the optional execution input accordion.

pluginSource.ts localizes the plugin source scope and inherited source controls. workflowMetrics.ts localizes reliability labels, categories and remediation suggestions.

dagApprovals.ts localizes history, checkpoint results, recorded votes and run approval labels.

channelApprovals.ts localizes Telegram preview, setup warnings, fallback and decision source in EN and HE.

workflowRun.ts explains the ten-second active-run refresh in EN and HE.

dagApprovals.ts includes EN/HE guidance when an open approval is no longer on the pending page.

runAudit.ts owns EN/HE timeline and reconciliation copy.

`workflowApproval.ts` provides matched Hebrew and English single-PR merge button labels and approval position text for sequential merge gates.

prGovernance.ts localizes the PR review details disclosure and singular/plural blocker count in English and Hebrew.

AI-41 localizes proposal dependencies, capability state, and setup guidance in workflowChat.ts for English and Hebrew.

AI-49 Workflow Chat localizes the channel trigger badge and activation status.

Approval card preview, setup hints and source labels cover both Telegram and Slack in English and Hebrew.

Ingress diagnostics localize outbound transport, app-token presence, reconnection and last Socket Mode acknowledgment.

Channel trigger relevance configuration, preview limitations and categorical decision reasons are localized in EN and HE.

Channel trigger sender restrictions and capacity controls are localized in English and Hebrew.

Workflow Chat labels and describes the scope of dashboard checkpoints in both locales.

Workflow Chat localizes the exact GitHub action preview link in both locales.

Channel checkpoint and Socket Mode readiness messages are localized in Hebrew and English.

AI-41 adds workflowChat.validationDetails in English and Hebrew for the optional
raw-server diagnostic disclosure. Primary validation/setup guidance remains
localized; technical server strings retain their original wording and LTR layout.


## AI-47 role acceptance: unassigned account guidance
AuthenticatedShell uses auth.authenticating and auth.noDepartmentAccess from the
English/Hebrew locale dictionaries. The unassigned-account guard retains current
canRead checks and displays localized guidance; no route or permission changes.


## AI-47 Chrome authentication acceptance
auth.accountUnavailable adds English/Hebrew disabled-or-inactive login guidance. AuthenticatedShell uses localized authenticating/noDepartmentAccess; raw unknown authentication failures retain their server detail.

DAG and workflow-chat EN/HE text now labels Continuation/Independent approval policy,
explains eligible self/author confirmation versus independent decisions and states
that protected GitHub write approvals cannot be downgraded. Read-only guidance uses
the saved policy rather than claiming every approval excludes its initiator.


## AI-47 terminal approval locale acceptance
workflowApproval.ts owns confirmAction/cancel in EN/HE for terminal decision confirmations; expiry formatting uses the current locale.


## AI-47 workflow and navigation locale completion
workflowHub.ts owns workflow list/run/action labels and navigation.ts owns shell navigation/department/logout labels in EN/HE. workflowRun.ts now covers log controls, state guidance and metadata labels. Canonical machine statuses and user/provider content are not translated.

sharedWorkspace.ts owns English and Hebrew shared repository configuration, role, evidence, approval, reconciliation and recovery strings.

workflowChat supplies English and Hebrew labels for the conversation, back link, starter prompt guidance and preview.
The linked-account copy covers GitHub's private PR verification alongside
Telegram and Slack in both languages.

GitHub credential mode and App repository validation use localized connector
resource copy.

`repositoryBrowser.ts` provides English and Hebrew branch-loading feedback
and the PR diff dialog labels and result states.

`workflowImpact.ts` owns English and Hebrew workflow PR impact labels,
publication windows, empty and error states.
It also owns the reconciliation action, branch search and partial outcome labels.

`workflowEvaluation.ts` owns bilingual rubric, sample and evaluation labels.
The sample-size label describes the runs to score per revision.
It describes the optional background sample percentage in both languages.
`locales/en.ts` and `locales/he.ts` also keep parity for `retrospectives.*` (including `statusExpired`, `loadFailed`, `adminRequiredTooltip`, `selfApproveBlockedTooltip`) and `orchestrations.*` (including `selfApproveBlockedTooltip`).

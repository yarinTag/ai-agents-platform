# AGENTS.md - UI Component Library & Design System

DagApprovalsInbox binds isolated decisions to a selected, current evidence
digest. Render evidence as text and abort stale detail requests on scope change.

`workflows/WorkflowDomainField.tsx` lists project-free domains for the
assigned agent in the workflow department. Managers can create a domain
immediately. Changing agents clears the selection. Workflow Logs shows
the recorded writer epoch, base, promotion outcome and resulting version.

`workflows/ResourceLocksPanel.tsx` displays active/stuck workflow resource locks,
ownership state, queued webhook counts, missing evidence tags, clean-terminal
retirement, and the two-step nonce-challenge / signed-receipt reconciliation modal.

`WorkflowStepsPanel` uses the localized workflow skills and workspace section
heading in both supported languages.

`ToolOutputPages` opens on demand from a finished call in Workflow Logs. It binds each request to the execution, step and call, cancels it on scope change, and displays one saved page at a time. Mini-Chat uses the shared compact timeline without an output page scope.

Workflow step definitions preserve `max_retries`, `retry_backoff_seconds`
and `allow_failure` on the YAML and JSON authoring paths.
`WorkflowStepAttemptFields` accepts ordinary Direct steps and valid read-only
`script.run` steps, with a distinct explanation of exact-source retries and
confirmed optional failure. The shared timeline renders `script_exit` using
its recorded code and status.

Mini-Chat only mounts `ChatTaskTrace` for the task confirmed by the current
conversation response. The reader resumes with its last cursor after a
transport failure, clears replaced or revoked activity, and shows up to
160 recent display events using `StepEventTimeline`. The compact chat
timeline keeps expandable details and diffs and hides raw JSON.
Session changes, successful sends and new attempt start times reset the view.
Task banners and approval prompts use the same selected task identity.

`RuntimeMarkdown` shares the locked `react-markdown` and `remark-gfm`
renderer across assistant messages, previews and workflow output. It renders
headings, lists, tables and code fences, scopes footnotes per instance,
and constrains links to absolute HTTP(S) URLs without credentials and
its own footnote anchors. External links open with `noopener noreferrer`.
`rehype-highlight` colors explicitly labeled supported fences using text AST
nodes. Highlighting is bounded to 8,192 code units per fence and 24,576 per
message; oversized, unlabeled and unknown fences preserve their text. Language
autodetection is disabled. Highlighted markup remains escaped.
Raw HTML is skipped. Images render alt text without requesting the source.
Available reasoning summaries appear when their timeline row is expanded.
Completed reasoning rows show recorded `duration_ms` only with a recognized
`duration_source`. Observed block time and visible delta delivery span have
distinct localized labels. Provisional and historical rows without timing
evidence omit elapsed time.

`StepEventTimeline` groups tool observations and connector details by the
exact observation ID. Legacy SDK records use their explicit provider call
ID. Ambiguous records stay separate. A card can expose parameters, output,
elapsed time, outcome, PR evidence and the unified diff. It only shows a
running state when a start is visible and the enclosing execution is live.
Read, Write, Edit, Bash, Glob, Grep and MCP tools use distinct decorative
icons; unknown tool names fall back to a generic icon. A known live tool
displays a running spinner.
History pages can display an incomplete call without inventing its outcome.

Workflow builder types preserve `git.clone` source arrays and
`script.run` references to their producing step and repository alias.
GitLab sources accept `provider: gitlab` and a numeric `project_id`.
`submodule_paths` maps a parent path to a declared child alias.
The script configuration type includes dependency cache kind and lockfile.

The builder round-trips `agent.session` with Slack binding and root thread or
GitHub connector and numeric repository and PR IDs. Both support timeout and
turn limit. Run controls enable Stop for a cancellable `WAITING_INPUT` run.
Linked Accounts shows the GitHub verification PR and the existing confirmation.

`workflowBuilderTypes.ts` models `script.run` and the script interpreter, path,
arguments and accepted exit codes for YAML round trips.

`WorkflowExecutionGraph` shows captured required and optional conditional
dependency labels, plus the persisted status and reason when a step is skipped.

`WorkflowSchedulePanel` renders the Workflow Settings schedule status and uses a
revision-bound write to enable or disable the saved UTC cron expression. It ignores
superseded requests and exposes a reload after a revision conflict.

`StepEventTimeline` renders Direct API tool starts and finishes with translated
outcome labels and duration in milliseconds. Historic tool event shapes and
connector result evidence still render through their original cases.
`StepEventHistory` renders one scoped replay page at a time. Opening captures the
current exclusive `before` position. Older pages advance from the response and
Newer returns to the previous position. Closing cancels the request and clears
the page. Reopening starts at the current boundary. Pages in one open history
share an anchor. A stale anchor clears the page and requires fresh execution
detail before reopening.
`model_progress` rows display the stream phase without provider content.
`assistant_note` displays bounded repository sandbox text as plain text.
`assistant_preview` keeps the latest update for each preview ID and visibly
renders its text. `UnifiedDiffView` renders recent file change diagnostics
with line numbers, add/remove highlighting and an explicit truncation label.
`WorkflowExecutionGraph` groups captured nodes by dependency stage, then
overlays persisted step states. Only an observed node opens step logs.
`WorkflowRunControls` uses confirmed operator actions for queued cancellation and
active stop requests and rerun. The rerun button uses server-local background execution and confirms the
saved revision before submitting. History rows use the compact button variant
and share the API flags instead of deriving permissions from row status.

AgentDeskDrawer/useAgentDesk hydrate absent repo_path as ''. Quick paths contain
only agent.repo_path when present and '.', without an implicit developer workspace.
Workflow generation/skill attachment examples use example-org/example-repo and
/path/to/skills. These are display examples, never inferred execution targets.

Builder context changes preserve unapplied Create YAML. Skill creation shares
conversion generation fencing: stale responses cannot attach skills, convert YAML,
close the new modal or reset its form. Context changes reset creatingSkill; library
writes already dispatched can still complete. A newer edit also invalidates attachment.
A separate skill-generation settlement guard clears its spinner after a newer edit
without clearing a newer skill request; both generations invalidate on context change.
Role regression coverage includes undefined legacy params and verify-to-edit
transition, preserving explicit engine/unrelated settings and original inputs.
PrEvidence readiness uses review_requirement_satisfied with a nullish legacy
review_approved fallback. Exemption does not imply an observed human approval;
all existing revision, CI, branch-policy and blocker gates remain required.

AI-47 Chrome role acceptance: DagApprovalsInbox shows localized read-only guidance
for a current pending approval when server can_decide is false, distinguishing a
recorded personal vote from missing authority/separation of duties. This adds no
authority or API field; current server decisions and stale-row handling remain
authoritative. History and vanished pending rows do not show this eligibility hint.

AI-41 acceptance: WorkflowChatModal retains the localized rejection summary,
resource badges and setup links after current-policy rejection. Raw server errors
are in a collapsed localized validation-details disclosure, rendered wrapped LTR;
they neither replace the proposal nor enable creation. No server API changes.

## 1. Overview & Directory Mission
The `src/components/` directory provides modular, reusable, and typed React components implementing the platform's robotic dark aesthetic. All components adhere to Ant Design v6 dark tokens, strict TypeScript interfaces, and consistent color palettes (Emerald `#10b981`, Deep Obsidian `#0a0d12`, Slate borders `#30363d`).

---

## 2. Component Subsystems & Directory Catalog

### 2.1 `layout/` - Application Shell & Headers
* **[`AppLayout.tsx`](layout/AppLayout.tsx)**:
  * Master application shell wrapper with collapsible sidebar state (`collapsed`).
  * Integrates `OfficeTopBar` at the top and `AppSidebar` on the left.
  * Provides flex layout with fluid height (`calc(100vh - 52px)`).
* **[`AppSidebar.tsx`](layout/AppSidebar.tsx)**:
  * 4 structured navigation sections:
    1. **`OPERATIONS`**: Office Canvas (`/`), Live Flow (`/flow`), Agents Roster (`/agents`).
    2. **`TOOLS & PLUGINS`**: Plugins Hub (`/skills`), MCP Hub (`/mcp`), Tasks Queue (`/tasks`).
    3. **`WORKSPACE & DATA`**: Projects (`/projects`), Schedule & Calendar (`/calendar`), System Metrics (`/dashboard`).
    4. **`ORGANIZATION & GOVERNANCE`**: Org & Teams (`/organization`).
  * Responsive collapse/expand transition (68px ↔ 230px).
  * Color-coded status badges (`LIVE` in green, `MCP` in cyan, `ORG` in purple).
* **[`OfficeTopBar.tsx`](layout/OfficeTopBar.tsx)**:
  * Top header bar with real-time digital clock (`hh:mm:ss a`).
  * Clickable organization badge with building icon, triggering `OrgHierarchyModal`.
  * Multi-department switcher dropdown (`Select`) bound to `activeDepartmentId` in `AuthContext`.
  * User profile chip with role tag (`admin`, `lead`, `member`) and popconfirm logout button.

### 2.2 `robotic/` - Specialized Platform Design System
* **[`ModelSelector.tsx`](robotic/ModelSelector.tsx)**:
  * AI model dropdown component combining static catalog (`src/constants/models.ts`) and live backend models (`getAvailableModels()`).
  * Groups models by provider: *System Default*, *Anthropic Claude*, *NVIDIA NIM*.
  * Displays tier badges (`Executive`, `Architect`, `Coding`, `Fast Worker`), context window size (`200K`, `128K`), and descriptions.
* **[`DepartmentSelect.tsx`](robotic/DepartmentSelect.tsx)**:
  * Dropdown for assigning departments to agents or tasks.
  * Automatically pulls departments from `AuthContext` and supports custom department entry if needed.
* **[`CollapsiblePluginCard.tsx`](robotic/CollapsiblePluginCard.tsx)**:
  * Robotic card component representing a skill/plugin package.
  * Expand/collapse toggle with smooth animated accordion header.
  * Shows source path, git repository URL, and nested skills list with action buttons to inspect or test.

### 2.3 `org/` - Organization & Governance Tabs
* **[`DepartmentsBudgetTab.tsx`](org/DepartmentsBudgetTab.tsx)**:
  * Displays department grid with monthly budget limits, active spend, and assigned department lead.
  * Includes modal for creating new departments with initial budget and description.
* **[`TeamInvitationsTab.tsx`](org/TeamInvitationsTab.tsx)**:
  * Manages department membership roster.
  * Multi-email bulk invitation modal with role assignment (`admin`, `lead`, `member`).
  * Displays pending invitation status and direct invitation link copying.
* **[`OrgUsersTab.tsx`](org/OrgUsersTab.tsx)**:
  * Comprehensive roster of all organization users, roles, email addresses, and associated departments.

### 2.4 `auth/` - Multi-Tenant Authentication Forms
* **[`SignInForm.tsx`](auth/SignInForm.tsx)**:
  * Clean credentials form (email & password) with loading indicator.
* **[`RegisterOrgForm.tsx`](auth/RegisterOrgForm.tsx)**:
  * Full onboarding form for new organizations: Organization Name, Subdomain Slug (auto-slugified), Admin Name, Admin Email, and Admin Password.
* **[`AcceptInviteForm.tsx`](auth/AcceptInviteForm.tsx)**:
  * User onboarding form for accepting email invites: Invitation Token, Full Name, and Password setup.

### 2.5 `workflows/` - Workflow Builder & DAG Canvas
* **[`CreateWorkflowModal.tsx`](workflows/CreateWorkflowModal.tsx)**:
  * 4-tab workflow builder modal:
    1. **Basics**: Name, description, department scope, and optional cron expression.
    2. **MCP Scope & Channel Bindings**:
       * Selectable MCP connectors and tools.
       * Searchable multi-channel `<Select />` filtering across configured `allowed_channels` arrays (Slack channels, Telegram chats).
       * Searchable GitHub/GitLab repository `<Select />` populated both from connector configuration (`allowed_repos`, `default_repo`) and live repository discovery (`discoverMCPResources`).
    3. **Visual DAG Builder**: Step builder with agent assignment, skill execution, and dependency linking. Deleting a step (`handleDeleteStepByKey`) automatically cleans up and bridges `depends_on` references in downstream steps.
    4. **Live YAML Playbook**: Bidirectional synchronization between visual DAG state and raw YAML definition (`definition_yaml`).
* **[`WorkflowCanvasGraph.tsx`](workflows/WorkflowCanvasGraph.tsx)**:
  * Interactive DAG workflow diagram showing execution nodes, triggers, channel connectors, and directed dependency edges.
  * Supports `onDeleteStep?: (stepKey: string) => void` allowing users to delete a step directly from its node card on the canvas or from the Step Details inspector modal.

### 2.6 `office/` - Spatial Simulation & Workstations
* **[`AgentsOfficeV3Canvas.tsx`](office/AgentsOfficeV3Canvas.tsx)**:
  * High-fidelity 2.5D isometric office workspace with zoom/pan controls.
  * Features central AI brain core surrounded by department hubs (Engineering, Operations, Marketing, Executive).
  * Animated agent workstations with live glowing status dots indicating idle, working, or waiting states.
* **[`PixelOfficeCanvas.tsx`](office/PixelOfficeCanvas.tsx)**:
  * Procedural HTML5 canvas pixel art renderer powered by `PixelRenderer.ts`.
  * Animated characters, desk furniture, computer monitors, and status thought bubbles.
* **[`OfficeRightSidebar.tsx`](office/OfficeRightSidebar.tsx)**:
  * Department quick filter bar.
  * Active running agent roster with progress indicators.
  * Real-time activity feed streaming platform events.
  * Task creation and direct dispatch input.
  * *Note: Legacy Shared Memory panel has been completely removed.*
* **[`AgentDeskDrawer.tsx`](office/AgentDeskDrawer.tsx)**:
  * Slide-over drawer showing detailed workstation status when an agent's desk is clicked on the canvas.

### 2.7 Other Component Subsystems
* **`agents/`**:
  * [`CharacterSelector.tsx`](agents/CharacterSelector.tsx): Sprite avatar picker.
  * [`HierarchyEditor.tsx`](agents/HierarchyEditor.tsx): Tree representation of agent manager-subordinate relationships.
  * [`TemplateGallery.tsx`](agents/TemplateGallery.tsx): Ready-to-use agent role templates.
* **`approval/`**:
  * [`ApprovalModal.tsx`](approval/ApprovalModal.tsx): Human-in-the-loop (HITL) prompt dialog for approving sensitive actions.
* **`chat/`**:
  * [`AgentMiniChatDrawer.tsx`](chat/AgentMiniChatDrawer.tsx): Embedded live conversation drawer with session history and prompt dispatch.
* **`common/`**:
  * [`FolderPickerModal.tsx`](common/FolderPickerModal.tsx): Host filesystem directory browser for selecting local workspaces.
  * [`OrgHierarchyModal.tsx`](common/OrgHierarchyModal.tsx): Standalone modal wrapper for organization and team management.
  * [`RuntimeSetupModal.tsx`](common/RuntimeSetupModal.tsx): First-run runtime provider configuration.
* **`memory/`**:
  * [`ProjectSharedMemoryModal.tsx`](memory/ProjectSharedMemoryModal.tsx): Project-level knowledge base and ADR viewer.
* **`scheduler/`**:
  * [`CronBuilderModal.tsx`](scheduler/CronBuilderModal.tsx): Visual cron expression generator and validator.
* **`warroom/`**:
  * [`WarRoomModal.tsx`](warroom/WarRoomModal.tsx): Multi-agent deliberation session modal.

---

## 3. 🔄 Mandatory UI `AGENTS.md` Synchronization Rule

### Component composition and state ownership (2026-10-29 refactor)

`App.tsx` lazy-loads optional route views through `LazyFeatureRoute`. `FeatureErrorBoundary` contains lazy-import and render errors to a feature subtree; `FeatureUnavailable` provides localized retry/navigation guidance. Explicit retry creates a new lazy component and boundary instance. It cannot guarantee recovery from permanent module errors or browser-cached failed modules; sidebar navigation remains outside this boundary. Event-handler and arbitrary asynchronous request failures still require handling inside their owning feature.

`FeatureCapabilityGate` reads the authenticated capability report only for routes with a declared router key. DISABLED/UNAVAILABLE blocks that route; DEGRADED warns; an unavailable report warns and lets the route try its own API calls. Mixed-resource hubs (Office, Live Flow, Agents/templates, Calendar/approvals and MCP/workflows) have no outer router gate so one missing capability cannot hide independent sections. Their resource owners handle scoped read errors. Runtime service state never blocks task-list/configuration pages. STARTING/STOPPING are informational and the actual endpoint remains authoritative. Requests cancel on route/tenant/department change. The report grants no permission and raw reasons/exceptions are not displayed.

`OptionalRuntimeSetup` loads first-run setup under its own error boundary. Setup can now be deferred using close/Escape/Configure runtime later, preserving access to unrelated routes even with no runnable provider. Execution is still governed by backend runtime availability. `AppLayout` uses a viewport-constrained outer shell and independently scrollable route content/sidebar so failure panels do not remove navigation.

Large components are composed from domain state hooks and presentation panels. Public component names and existing props remain compatible; shared prop contracts live in sibling `*Types.ts` modules. Views import hook symbols as types when they only need `ReturnType<typeof hook>`, avoiding a runtime dependency back into their state owner.

* Workflow builder: `CreateWorkflowModal` composes `useWorkflowBuilder` with `WorkflowGeneratorPanel`, `WorkflowDiagramPanel`, `WorkflowStepsPanel` and `WorkflowYamlPanel`. The hook owns loading, all draft state, YAML conversion, skill creation and save actions. `workflowBuilderTypes.ts` owns `WorkflowStep`, `AttachedSkill` and modal props; the legacy modal continues to re-export its two public types. Agent choices now load from the authorized agents API; the former workflowBuilderDefaults.ts static choices were removed. The initial extraction preserves endpoint contracts; the incoming native edit/revision contract is integrated below.
* `WorkflowStepAttemptFields` edits `max_retries` (0–3), `retry_backoff_seconds`
  (0–60 when retries are enabled) and `allow_failure` under Step settings for
  ordinary Direct API steps. Connector, shared workspace and special action
  scopes use the server's eligibility rules. If a scope change conflicts with
  configured values, the editor offers an explicit reset. YAML conversion and
  save retain server validation.
* Workflow graph: `WorkflowCanvasGraph` retains zoom, DAG depth calculation and selected-node state. `WorkflowStepInspector` displays selected-step details and calls the parent's visibility setter. Graph props/step/skill types live in `workflowGraphTypes.ts`; legacy graph exports of step/skill types remain available.
* Agent mini-chat: `useAgentChat` owns session/history loading, polling cleanup, message/task state and approval/send/session actions. `AgentChatContent` renders conversation/task content, while `AgentMiniChatDrawer` renders navigation, session selection and composer. The null-agent guard remains in the public drawer; derived supervisor state tolerates a null agent inside the hook. Prompt presets remain owned by the drawer. Props live in `agentChatTypes.ts`.
* Desk/sidebar: `useAgentDesk` owns forms, resource loading and dispatch/configuration actions; it always returns a model, derives no agent tasks when selection is null, and guards dispatch/save actions without an agent. `AgentDeskDrawer` owns tab presentation and the null-agent rendering guard. `useOfficeSidebar` owns department choices, task filtering and dispatch/deletion actions; `OfficeRightSidebar` renders their controls. Contracts live in `agentDeskTypes.ts` and `officeSidebarTypes.ts` respectively.
* Isometric office: `useOfficeCanvas` owns department/desk projection, agent/task lookup, live mission dispatch and viewport handlers. `OfficeDepartmentPlatforms` renders platform/desk/avatar/HUD content; `OfficeConnectionBeams` renders SVG walkways and particles. `AgentsOfficeV3Canvas` retains viewport containment, central dispatch hub and controls. Shared contracts are in `officeCanvasTypes.ts`. Position formulas, transform order, zoom limits and click callbacks are preserved by relocation.
* War room: `useWarRoom` owns session and detail requests, creation, messages and synthesis state/actions. `WarRoomModal` renders the same session sidebar/forms/detail content; `warRoomTypes.ts` owns its props. Existing endpoint calls and response handling remain unchanged.

These changes were reviewed through source reading only. No tests, build, lint, type checking, startup or live requests were run, so compilation and rendered behavior are not established by this refactor record.

> [!IMPORTANT]
> **Every time any component in `src/components/` is added, modified, or refactored, the developer/agent MUST update this file (`src/components/AGENTS.md`) as part of the same task.**
>
> Checklist on component changes:
> 1. Document any added or changed TypeScript props interfaces.
> 2. Detail any new subcomponents or exported utilities.
> 3. Verify dark theme token adherence (`#0a0d12`, `#161b22`, `#10b981`).
> 4. Ensure no hardcoded Hebrew strings are present (use i18n keys).

## Final review resource behavior
ResourceWarning shows scoped failed reads with a retry action. Workflow builder resources are loaded by useWorkflowResources, with empty configured-resource defaults and shared configuredResourceValues projection. Required unavailable resources block dependent save/generation and remain visible in a warning. Chat history/session/approval/task reads distinguish failures, ignore obsolete completions and use current selected-session refs during polling; history/session failure blocks sending to an uncertain conversation. These changes were reviewed from source only.

## Viewport shell scrolling
AppLayout constrains the outer shell to 100dvh with overflow hidden. The 52px top bar cannot shrink; the remaining body flexes with minHeight=0. Sidebar and Content fill that body. Navigation and right-hand content scroll independently, so long pages cannot scroll the menu off screen. Content uses minWidth=0/minHeight=0 to prevent flex overflow; office content keeps its existing hidden-overflow canvas behavior. Sidebar parent routes remain highlighted for nested routes such as workflow logs.

## Workflow editing and history components
CreateWorkflowModal accepts optional `workflow?: PlatformWorkflow | null`. Edit mode hydrates existing name/description/schedule/webhook settings, steps, skills, MCP grants and channel binding, opens the builder tab, and submits updateWorkflow with expected_revision and an optional change note. It preserves unknown root/step fields and metadata when roundtripping YAML, uses stable IDs and excludes connector-discovery defaults from overwriting edit state. Flow dependencies are reflected in visual steps and removed edges are reconciled. Conversion requests are sequenced to prevent older responses replacing newer edits; saving is disabled during conversion or invalid visual definitions. Dirty raw YAML must be applied before switching tabs. Missing/legacy step aliases are normalized for the builder. Creation remains supported by the same component.
WorkflowHistoryDrawer displays newest-first saved revisions, actor/time/summary, changed-field tags, per-field before/after values and full snapshots. It loads 50 revisions per page with an older-revisions action and handles scoped errors/retries. Legacy baselines explicitly indicate that earlier changes were not tracked. It provides inspection, not one-click restore.

The merged edit contract is implemented inside the extracted `useWorkflowBuilder` rather than restoring the monolithic component. `WorkflowDiagramPanel` supplies `handleDeleteStepByKey` to the graph; node/inspector deletion callbacks accept `(stepKey: string) => void | Promise<void>`. `workflowBuilderTypes.ts` owns the optional workflow prop. Resource discovery skips MCP/channel/repository defaults in edit mode and preserves configured GitHub/GitLab/local Git sources plus live discovery. Raw YAML editing invalidates older visual conversion responses. New drafts start with empty configured-resource defaults; their YAML refreshes after resource loading. History reads use request generations so an older workflow response cannot replace another workflow's history.

## Workflow Assistant removal (2026-10-31)
AppSidebar Operations no longer links to `/workflow-assistant` and OfficeTopBar no longer registers that route. Workflow creation and AI generation remain inside the dedicated `/workflows` hub (`CreateWorkflowModal`).

## Direct API provider & model selection controls (2026-10-31)
`RuntimeSetupModal` presents Direct HTTP API providers (`NVIDIA NIM`, `Anthropic`, `OpenAI`, `OpenRouter`) without the legacy CLI toggle. Operators can select the primary API provider, toggle additional enabled providers (`enabled_providers`), enter or override provider API keys (`Input.Password`), and choose the default model per provider from a searchable `<Select>` populated with that provider's catalog (`provider.config.models`). Saving dispatches `platform:runtime-changed`, and `ModelSelector` listens for `platform:runtime-changed` to reload `/api/v1/models/` so model dropdowns across the platform always reflect the configured provider(s).

## New WorkflowChatModal and hook
WorkflowChatModal({onClose,onCreated}) is mounted by Workflows while open. It offers example prompts, a plain chat textarea (Ctrl/Cmd+Enter sends), configured-model label, current department selector, a simple vertical step preview and explicit creation. Resource details are collapsed by default and show exact allowed repo/channel/tool IDs. No fabricated defaults are inserted. The preview's ready/errors and authoritative draft job ID come from the server. It saves inactive and shows a success message; onCreated refreshes Workflows.
useWorkflowChat owns context reload/cancellation, private job polling (1.5s; transient failures retry after4s), create/stop, stable request IDs on retried submissions, and listener cleanup. The department is fixed during a conversation; Start over clears in-memory chat before switching. Runtime settings changes refresh metadata, not the submitted job selection. Closing an active chat requests cancellation; failed cancellation keeps the window open. Conversation/resource data is not browser-persisted. New typed DTOs are in types/workflowChat.ts; requests use the shared services facade.

Chat reconnect correction: useWorkflowChat separates transient connection errors from action/model errors, clears connection errors after successful reads, and reports network/timeout/HTTP/422 details instead of a generic banner. workflowChat URL query IDs recover authorized stored messages/result after refresh. Sending is blocked while an unresolved recovery is pending; Retry reconnects, and Close remains available. The model label uses the submitted job model when a job exists.

WorkflowChatModal's resource list adds Available/Unavailable status from connectors[].execution_supported. A connected integration without a supported granted execution tool is shown unavailable; this does not alter credentials or grants.

Workflow destination selectors now use channel_labels for option labels and retain exact IDs as option values. useWorkflowResources exposes getChannelLabel(provider,id); builder persists channel_name independently of channel_id. Diagram nodes and final publish caption prefer channel_name. Workflow chat previews/resource lists resolve labels by connector_id+channel_id from the authorized catalog. Unknown labels fall back to IDs. Delivery payloads and governance scopes never resolve labels as identifiers.

WorkflowChatModal previews equipped skill names per step and lists organization plugin skills in the resource panel. It preserves exact skills IDs through proposal/confirmed creation.

WorkflowStepsPanel replaces Connected Skills/Step Skills with one Workflow Skills
section, describing inheritance and direct-action exclusion. No per-step selector
remains. workflowSkillSelection.collectWorkflowSkills deduplicates root+legacy
step selections for saved definitions, generation and YAML import. Builder saves
root AttachedSkill objects and strips per-step skills on visual export, allowing
removal from the shared selection to take effect. Plugin attachments prefer their
canonical path IDs. AI chat previews show one shared skill list, including old
step assignments. Existing raw YAML remains readable without automatic DB edits.

WorkflowChatModal renders planned agent entries using the localized dedicated-runner-on-confirmation label. It preserves the reserved ID in authoring payloads; backend creation replaces it with the real runner ID.

Workflow manual agent selection uses getAgents() rather than a static role list.
useWorkflowResources filters to the selected department or org-wide agents and
excludes other workflows' runners; an existing workflow may select its own runner.
A new workflow exposes the explicitly planned __workflow_runner__ option. Default
new steps select that option, not invented role IDs. Refresh clears stale options;
loading failure blocks saving via the existing resource error path, with no fake
agent fallback. Changing department/workflow reloads the source. No live checks.

## Workflow settings drawer
`workflows/WorkflowSettingsDrawer.tsx` (opened from the Workflows row **Settings** action) loads GET `/api/v1/workflows/{id}/settings` and edits three settings: **Model** (`WorkflowModelSelect.tsx`: Platform default, tiers from `getModelTiers()`, catalog models from `getAvailableModels()`; "default"/null both mean platform default and save as `model: null`; a saved value absent from the catalog stays selectable as "Saved value"), **Machine size** (Segmented small/medium/large with server `machine_sizes` cpus/memory/pids; applies only to repository-sandbox steps) and **Network access** (tags Select of exact hostnames, normalized like the server, max `max_allowed_hosts`; empty = no network). Save sends `expected_revision` from the last load. 409 keeps the edited values, disables Save and offers **Reload latest**; 400/422/403 show the server detail. A `settings_error` renders a warning and allows saving the shown defaults to repair. `can_manage=false` renders everything read-only with the org-admin/department-manager explanation.

`workflows/WorkflowSecretsSection.tsx` lists secret metadata (name, Encrypted/External tag, ARN or `••••••`, updated_at) with Replace (re-PUT same name) and Delete (Popconfirm), plus an add form (name, Encrypted value via `Input.Password` or External AWS Secrets Manager ARN). Values are write-only: held only in the antd form store while typing, cleared on every submit (success or failure), never put in React state, logs or browser storage, and the input carries new-password/password-manager ignore hints. `workflowSettingsRules.ts` mirrors server rules (secret name regex, reserved names, `PLATFORM_*`, 32768-byte value limit, ARN pattern, hostname regex) for early feedback only; the server stays authoritative. Its `describeApiFailure` shows only `msg` text from FastAPI 422 bodies because their `input` field can echo a submitted secret. Copy comes from `i18n/workflowSettings.ts`. No build/type check/runtime verification was run.

### StepEventTimeline (`workflows/StepEventTimeline.tsx`)
Renders persisted runtime events (`Array<Record<string, unknown>>`) as compact rows: local time, kind tag and a one-line summary from `describeEvent`. Kinds are the exported string enum `EventKind`, and `describeEvent` switches over it exhaustively (a `never` check), so a new kind fails type checking until it has a branch. Unrecognized runtime types map to `EventKind.Unknown` but keep their original label. That function covers stderr/raw content, error.message, result text plus reported cost, direct tool_use/tool_result, CLI assistant/user message parts (text, tool_use, tool_result), system session IDs and end_of_output. Unknown shapes fall back to clipped JSON. Each row toggles full text (More) or the raw event (JSON). Event content is rendered as React text, never HTML. Used by `pages/WorkflowLogs.tsx`.

## Reasoning runtime events (2026-11-01)
StepEventTimeline recognizes reasoning_summary with a separate geekblue Reasoning summary label, preview, full text expansion and JSON control. status=not_returned explains missing provider-visible reasoning. Existing authorized Workflow Logs data and export apply.
Direct `reasoning_summary` events with `status: streaming` render in the same
expandable row as their final summary. Snapshots sharing `preview_id` replace
the visible row while keeping the persisted replay intact.


StepEventTimeline recognizes usage events as Usage & cost: per-call tokens, price/source, run total and cumulative session total with full-text expansion. Result rows use cost_summary when present. Unknown price remains explicit, and known zero remains visible. Existing reasoning/tool chronological ordering is retained. No runtime checks performed.
Usage and result rows pass the selected locale to the shared cost formatter,
including the known subtotal for incomplete usage.

## OfficeTopBar route indicator & runtime/org header items removal (2026-11-01)
`layout/OfficeTopBar.tsx` removes the `routeTitles` dictionary and center "Current View Indicator" badge (`LIVE FLOW`, `AGENTS ROSTER`, etc.), as well as the header `Runtime settings` button and the organization badge right after it. Left section retains the menu collapse toggle, brand link, and `ACTIVE PLATFORM` badge; right section retains the department selector, user chip, logout button, and digital clock.
`common/RuntimeSettingsPanel.tsx` provides an inline card component for configuring Direct HTTP API providers, API keys, enabled providers, and default models, mounted in the `Runtime settings` tab of `pages/OrganizationPage.tsx` (`/organization?tab=runtime`). The sidebar exposes Org & Teams only; `/settings` is a legacy redirect.
`layout/OfficeTopBar.tsx` and `robotic/DepartmentSelect.tsx` resolve `d.id || d.department_id` for option values while displaying `d.name` as the option label, ensuring the initial `activeDepartmentId` matches its dropdown option.


WorkflowChatModal previews each typed workspace as repository plus read-files or code-changes/draft-PR badge. Resource catalog shows workspace_operations separately from connector tools; workspace-only capability contributes to availability. EN/HE labels live in workflowChat.ts. No permissions are changed by preview. No build/typecheck performed.


## Visual repository workspace authoring (2026-11-01)
WorkflowRepositoryFields is mounted once per step by WorkflowStepsPanel. It selects connector tools, read workspace, or write workspace with required draft-PR outcome; repository choices come only from the current department-authorized AI context catalog. It edits connector_id, repository, ref and pr_title inside existing step.params, clearing conflicting tool/channel scopes only on an explicit mode change. Workspace steps disable the connector-tools selector. Write mode requires catalog clone_repository and open_pull_request grants. This UI never changes grants or executes anything. WorkflowStep.params is now typed while retaining unknown extension fields. useWorkflowBuilder includes workspace connector IDs in root mcp_servers and preserves native params through visual/YAML round trips. useWorkflowResources loads one department context shared by all step fields, with stale-response disposal and independent catalog errors; there are no per-step network requests. Existing permission checks remain authoritative at runtime.
Both visual fields and AI preview show workspace_readiness errors as configuration warnings. Draft creation remains separate from execution. New labels are EN/HE in workflowChat.ts. No tests/build/typecheck/startup performed.


The existing Channel Binding → Notification Mode selector now offers Start/each step/completion, Start/completion, Completion only (success/failure), and None, retaining readable legacy modes. WorkflowChatModal previews the configured cadence alongside its channel instead of rendering progress updates as steps. No new settings page or notification stages. No build/typecheck performed.


Notification Mode now shows exactly four friendly options: Every step, Start and finish, Finish only, Off. Legacy final-only values display as Finish only without changing persisted semantics merely by viewing the form; selecting a mode uses its canonical value. Legacy entries are no longer offered in the dropdown. No tests/build/typecheck performed.

## Organization runtime setup
common/RuntimeSetupModal uses organization-specific runtime responses, reloads on organization change and offers explicit confirmation to revoke a stored provider key. Save/revoke/input controls are disabled for non-admins; backend authorization remains authoritative. Typed keys clear after submit (success/failure), cancel/close and organization change. No keys are returned or persisted in browser storage. EN/HE copy explains organization ownership and no server-global fallback. No build/typecheck/UI execution performed.

## Workflow execution engine selection
WorkflowBackendSelect.tsx is a focused settings control using server execution_backends descriptors. Pending engines are disabled; saved pending values remain visible with a blocking warning and explicit Direct API repair choice. WorkflowSettingsDrawer includes execution_backend in baseline/dirty comparison/save (legacy absent -> direct_api), preserving expected_revision behavior. Step-specific overrides are currently YAML params only. StepEventTimeline adds execution_backend / Execution engine rows with backend+transport. No CLI execution is advertised or enabled. No build/typecheck/render verification.

WorkflowBackendSelect now distinguishes implemented source support from configured deployment status. SDK options require configured!=false; saved unsupported/unconfigured selections remain visible with a warning. UI describes Claude as read-only repository support, not generic CLI/shell/PR execution. No build/typecheck/render verification.

Runtime setup automatic prompts wait for authenticated organization/user context and are shown at most once per user/organization per browser tab session (sessionStorage contains only the shown marker). Explicit Configure runtime still opens the modal. Missing organization keys remain execution-blocking; dismissal grants no credentials. No runtime verification performed.

StepEventTimeline recognizes completion_validation with a warning label, validation code, attempt, message and expandable redacted preview. Full diagnostic metadata remains accessible through the existing JSON toggle; no new request or log authorization boundary. No build/typecheck/render verification.

## Model filter type narrowing
WorkflowModelSelect filterOption checks for a value property before reading it because provider groups carry only label/options. Both group labels and leaf labels/IDs remain searchable. No any cast or disabled type check.

RuntimeSetupModal and RuntimeSettingsPanel expose the Anthropic-only Message Threads beta checkbox and retention/pricing notice. Both load providers[].config.message_threads_enabled and send message_threads_enabled on selection save. The Settings panel now reloads per user/org, clears submitted keys and restricts editing to administrators; backend remains authoritative. StepEventTimeline renders conversation_transport mode/reason/message count/request bytes, without thread IDs or message bodies. No build/typecheck/UI execution performed.

## Generic Connection Canvas & Organization/Skills Diagrams (`common/ConnectionCanvas/`, `org/`, `skills/`) (2026-11-03)
* `common/ConnectionCanvas/connectionCanvasTypes.ts`: Domain-agnostic topology contracts (`CanvasRootNode`, `CanvasGroupNode<T>`, `CanvasLeafNode<T>`, `CanvasStageGroup`, `CanvasBadgeItem`, `CanvasLegendItem`, `ConnectionCanvasLabels`) including `flowStageIndex`, `flowStageLabel`, `connectedToIds`, `connectedFromIds`, `useStageColumnsLayout`, and `defaultCollapsed`.
* `common/ConnectionCanvas/ConnectionCanvasNodeCard.tsx`: Memoized (`React.memo`) generic leaf node card using lightweight native HTML/CSS badges (`ContainedTag` with `title` attribute) instead of heavy Ant Design `<Tooltip>`/`<Tag>` instances, strict text-containment (`boxSizing: 'border-box'`, `minWidth: 0`, `overflow: 'hidden'`, `wordBreak: 'break-word'`, `WebkitLineClamp: 2`), `compactMode`, and interactive `highlightState` (`'selected' | 'upstream' | 'downstream' | 'dimmed'`).
* `common/ConnectionCanvas/ConnectionCanvasDiagram.tsx`: Reusable high-performance connection diagram with zero-re-render GPU pan/zoom (`requestAnimationFrame` + `translate3d(x, y, 0) scale(zoom)` applied directly to DOM refs), per-group collapse/expand (`collapsedGroupIds`), horizontal multi-stage flow columns (`useStageColumnsLayout`), upstream/downstream hover connection highlighting, and top-bar + floating bottom-right `+` / `-` zoom controls (`35%`–`200%`).
* `org/orgWorkflowsCanvasModel.ts`, `org/OrgWorkflowsCanvasTab.tsx`, `org/OrgWorkflowNodeCard.tsx`, `org/OrgWorkflowInspectorDrawer.tsx`: Organization & Department Workflows Canvas adapter mounted in `pages/OrganizationPage.tsx` and `common/OrgHierarchyModal.tsx`.
* `skills/pluginsFlowModel.ts` & `skills/PluginsConnectionCanvas.tsx`: Skills & Plugins Ecosystem adapter that classifies plugin skills into logical pipeline stages (`1. Entry & Routing ➔ 2. Discovery & Research ➔ 3. Spec, PRD & Design ➔ 4. Architecture & Eng ➔ 5. Planning & Build ➔ 6. QA & Governance Gates`) and resolves directed skill-to-skill flow edges (`connectedToIds`, `connectedFromIds`), mounted solely in the dedicated `Skills & Plugins Canvas` tab of `pages/SkillsCatalogTabs.tsx`.

## Plugin skill reference graph (2026-11-05)
`skills/PluginsConnectionCanvas.tsx` retains its public props and projects discovered packages
into `skills/PluginSkillFlowGraph.tsx`, replacing only the Skills canvas renderer. Organization
canvases retain the generic ConnectionCanvas implementation. The new graph uses fixed-size
skill buttons and SVG directed edges in the same scaled scroll surface; drag-background pan,
zoom (35–150%, reset 80%), search, package filtering, edge visibility and refresh are available.
Role columns are presentation categories, not enforced runtime ordering. A → B means A's
SKILL.md references B according to the server's connected_skills extraction. Hardcoded Core
lifecycle edges and frontend substring inference are removed. `pluginsFlowModel.ts` scans all
loaded packages for both incoming and outgoing links, deduplicates and ignores self/unknown
references. No API or skill definitions change.
Clicking a skill persists focus, highlights incoming edges/nodes amber and outgoing edges/nodes
green, and dims unrelated context. A detail panel shows package, role category, description,
clickable incoming/outgoing skills and a separate Open SKILL.md action using the existing
inspection callback. Filtered views include the focused skill's immediate neighbours across
package boundaries; Clear focus restores the filter alone. Custom registry skills remain visible
without invented relationships or plugin-instruction actions. No local tests/build/typecheck or
browser rendering were executed under the current runtime restriction.

## Skill connection audit and strict package filters (2026-11-05; supersedes reference-only flow)
`skills/pluginGraphModel.ts` owns pure `collectPluginGraphEdges` and
`visiblePluginSkills` projections. `PluginSkillFlowGraph` now uses optional typed
PluginSkill.skill_connections evidence, not legacy connected_skills or frontend preview
inference. Solid lines indicate instruction handoffs/declared lifecycle transitions;
dashed lines preserve conditional handoffs/optional DAG nodes. Include references is
off initially; enabling it adds dotted documentation/ordinary reference links. Aggregate
edges retain all evidence and conditions. Incoming/outgoing lists follow the selected
relationship view. Connection evidence and conditions expands exact source paths,
line numbers or JSON node IDs and source text. Missing legacy evidence prompts Refresh;
connection_warnings remain visible. Role columns are still presentation, not ordering.

Package filtering is now strict. Dropdown changes clear old focus/search, invalidate
pending reveal animation frames, end dragging and reset scrolling; search clears focus.
Cross-package inspector navigation explicitly selects the target package, rather than
injecting old-neighbour nodes. Source mode/path/repo changes remount the graph. These
rules supersede the earlier focused-neighbours-across-filters behavior. Existing props
and separate SKILL.md inspector callback remain. Tests are source-only, not executed.

Aggregated edges stay dashed if any declaration supplies a condition/optional flag;
another unconditional source must not visually erase that condition. Reference-only
edges remain dotted, and all individual declarations remain in the evidence panel.


## Role-aware shell and shared mutation controls (2026-11-05)
AppSidebar exposes Org & Teams with no separate Settings item; legacy /settings redirects to
/organization?tab=runtime. App shows DepartmentAccessPage for non-admins instead of administrative Org & Teams requests. DepartmentAccessPage
lists the current accessible department, account/membership roles and budget without mutations.
HierarchyEditor/template instantiation and agent management require canManage; chat/session
mutations require canOperate, including disabled keyboard submission. Host-native folder selection
is disabled. MCP configuration/testing/grants require isAdmin. Backend checks remain authoritative.
All feature instances remount on user/org/department/effective-role changes. No local rendering,
component execution or tests performed; contracts are in docs/access-control-audit.md.


WorkflowApprovalPanel polls the scoped per-execution approval API and renders report, pinned PR SHAs, expiry, actual merge receipts/status and authenticated manager/admin approve/reject confirmations. No bearer token is embedded in external links. WorkflowChatModal displays human gate/merge intent in preview. UI does not implement Telegram callbacks.


AI-14 static governance wireframes (docs/design/governance-wireframes.{svg,png}) use existing Ant Design palette/cards/tags/tabs. Actual robotic exports are DepartmentSelect/ModelSelector/CollapsiblePluginCard, not historical nonexistent RoboticHeader/Card names. Shared approval UI must separate decision from action/provider receipt; proposed middle-DAG continuation is not shipped by this design.

## AI-17 policy presentation
org/CapabilityGovernancePanel.tsx owns scoped catalog/policy/history loading, effective-role tabs, generation/AbortSignal guards and server save outcomes. CapabilityAccessTable shows independent authoring/execution facts and unsupported descriptors. CapabilityPolicyRules renders exact rule/resources/constraints. CapabilityPolicyEditor owns an unsaved draft, manager append-only controls, exact resource selection, preserved advanced constraints, before/after review, explicit CAS save and locked 409 recovery. common/DepartmentAccessPage mounts the panel for nonadmins and localizes scope descriptions. No provider calls, secret fields, localStorage drafts or authority derived from token claims. EN/HE/RTL contract: docs/design/capability-policy-editor.md.

CapabilityGovernancePanel explicitly initializes its optional AbortController ref for compatibility with the locked React type definitions; request cancellation semantics are unchanged.

Policy review drawer identifies organization/department target and exact scope ID. Refresh is disabled while a draft editor is open; cancelling an edit remains possible if its original option disappeared.


## AI-5 consolidated runtime settings navigation (2026-11-07)
The authenticated `/settings` route uses React Router Navigate with replace to `/organization?tab=runtime`, removing the legacy history entry. SettingsPage and its lazy import/sidebar item are removed. OrganizationPage validates `tab` against departments/workflows/team/users/runtime/capabilities, defaults missing/unknown values to departments, and updates only tab while preserving other query parameters. Browser back/forward and direct links select the corresponding tab. RuntimeSettingsPanel remains in the organization runtime tab; the existing non-admin DepartmentAccessPage route and capability/read guards remain authoritative, so redirects grant no admin access. No backend/provider behavior changes. Static source/diff review only; no local tests/build/typecheck/browser/startup under current runtime restrictions.

## AI-20 PR scopes and evidence
AI-20: workflows/PrPermissionSummary accepts WorkflowStep and displays exact declared connector/repository/tool requirements plus workspace clone/open-PR and terminal merge dependencies. It does not edit scopes or claim effective permission. PrEvidence accepts unknown structured data, validates fixed-host canonical PR and SHA compare links, renders historical v2 review/check/base facts, incomplete/legacy warnings, bounded blockers with recovery and action audit receipts. PrAuditEvidence renders execution pr_evidence; StepEventTimeline additionally renders structured tool_result content at its chronological event. WorkflowApprovalPanel uses the same pinned-subject/receipt renderer, localized state labels, expiration/read-only explanations, no-receipt warning and unknown-write reconciliation. Request generations reject stale polls/decisions after execution changes/unmount. Existing role/API checks remain unchanged.

WorkflowCanvasStep preserves optional WorkflowStep.params for the same requirements panel in WorkflowStepInspector; graph projection must retain these declarations.

Approval presentation permits one submitted decision per mounted scope and suppresses overlapping polls while the decision request is active. A pending/uncertain response stays disabled with reconciliation guidance; invalid expiration dates are nonactionable. Backend CAS remains authoritative.

When a receipt lacks immutable revisions, PrEvidence offers Current PR diff
at the canonical PR /files URL. A repository-workspace publication with the
provider-confirmed creation pin can open the authorized in-app diff.

Checks-only diagnostics preserve files_included=false and explicitly remain incomplete approval proof even when their CI facts pass; the UI never displays a full-review readiness badge for that result. API contracts assert this field survives the safe projection.

AI-23 ChannelBindingsPanel lists exact-scope channel bindings with provider icons, connector status, pagination and independent uses. Admins create, replace uses and remove with revision checks. Scope changes abort pending requests and discard drafts.

ChannelBindingsPanel uses the server catalog for provider labels, existing MCP channel choices and runtime availability. Provider icons are optional presentation.

ChannelBindingsPanel searches configured channel names and IDs. Options show saved names first and use exact IDs as values.

ChannelBindingsPanel shows channel_name and exact ID in the Channel column, with ID-only fallback.
The table shows the provider and connector status. Connector selection is part of the add form. DepartmentAccessPage exposes Channels and Linked accounts in separate tabs for non-admin users.

AI-29 WebhookDiagnostics lists Slack/Telegram connectors for organization admins. It resets on session, department, connector and tab changes and aborts outstanding requests. It shows local readiness, observed provider deliveries, and bounded failure summaries separately. Refresh loads current diagnostics. Check configuration runs a local readiness probe. Check public TLS explicitly asks the server for a point-in-time certificate check.

AI-26 ExternalIdentitiesPanel shows personal links and provider challenge commands with in-memory codes, expiry, abortable polling and confirmation of the observed provider ID. Department managers get a paginated inspection/revocation table; server can_revoke controls actions on shared links. DepartmentAccessPage embeds the panel for non-admins.

WebhookDiagnostics selects providers through the channel catalog ingress_supported flag. Setup hints remain provider-specific.

AI-32 ChannelTriggerPanel is available in the saved workflow builder and Settings drawer. It uses server-scoped bindings, revisioned save and a side-effect-free preview. Requests are aborted on unmount.

AI-35 DagApprovalsInbox shows the active department inbox and bounded prior outputs and recorded cost. Decision controls follow server can_decide; the workflow canvas can show WAITING_APPROVAL on steps from the inspected execution.

DagApprovalFields edits approval roles, TTL and quorum in the visual step builder. Steps with tools or action params must have those removed before conversion.
Workflow chat polls job status while generation is active. Terminal results do not reload the catalog, and authorization or missing-job errors clear the recovery URL to avoid a follow-up fetch of the same job.
Workflow chat Retry starts a new generation using the failed job's conversation. Workflow log approval details load on entry and when the log Refresh button is pressed.
LazyFeatureRoute resets its error boundary on pathname changes and explicit retries. Query changes, including the workflow chat recovery ID, preserve the mounted feature and its local state.
WorkflowChatModal displays saved generation diagnostics in an expandable section for failed chat jobs, including the job ID, provider, model, token counts and validation issue details.

WorkflowApprovalPanel keeps the decision submission guards and reloads on execution changes or an optional explicit refresh signal from Workflow Logs.
    1. **`OPERATIONS`**: Workflows (`/workflows`), Live Flow (`/flow`), Agents Roster (`/agents`).

The workflow builder scans plugin skills using the workflow department so its picker matches execution source selection.

The shared inbox presents checkpoint and terminal approval tables under Pending and History. Closing details retains the current table, page and filter.

ChannelApprovalFields renders Telegram destinations with Send and Approve enabled, direct dependency summary selection, a local preview, linked identity and administrator ingress readiness. Pending/history tables refresh while visible and display the recorded decision source.

Open approval tables poll every ten seconds without clearing visible rows during background reads.

DAG approval detail uses the latest polled row and disables deciding when the row leaves the pending page. Builder dependency edits clear an unavailable approval summary step.

RunAuditTimeline renders authorized execution provenance and receipt summaries with localized EN/HE labels and RTL.

RunAuditTimeline treats SQLite CURRENT_TIMESTAMP values as UTC. Invalid dates sort after dated entries.

WorkflowApprovalPanel polls the latest approval every three seconds when showing a live execution, displays PR position and cumulative receipts, and uses the approval ID for button confirmation and submission state. TerminalApprovalsInbox loads historical decisions by their own ID. Each new round requires a new human decision.

PrEvidence displays historical review logs as a compact PR entry with readiness and incomplete-evidence badges. A keyboard-accessible disclosure contains the blocker count, recovery guidance, pinned revisions and review details. Action receipts retain their visible reconciliation warnings.

AI-41 WorkflowChatModal shows DAG predecessor names, marks exact tool/resource references using persisted AI-40 clarification positions, and links to department access and MCP Hub setup. Ready previews identify their validated references; the server remains authoritative at creation.

Workflow Chat preview marks dashboard approval checkpoints using the same human approval badge as channel-delivered gates.

Workflow Chat handles a create-time HTTP 422 with validation errors by applying the current errors and clarification positions to the preview and disabling creation until the draft changes.

WorkflowChatModal previews the selected channel trigger and pattern with activation status. The server binds the principal at confirmation.

AI-49 the approval editor accepts Slack and Telegram Send+Approve bindings. Approval inboxes and run audit distinguish the two verified providers.

WebhookDiagnostics distinguishes webhook, polling and Socket Mode. Socket readiness shows only app-token presence, reported connection state and last acknowledgment time. Approval previews only require HTTPS in webhook mode.

ChannelTriggerPanel edits optional relevance criteria and minimum confidence, distinguishes first-filter matches from model classification in preview, and renders recent categorized decisions with scoped run links.

ChannelTriggerPanel exposes provider sender IDs, cooldown, hourly limit and a sample sender for deterministic preview.

WorkflowApprovalPanel releases the local submit guard on definitive declined requests while retaining the approval ID guard on responses with uncertain acceptance.

Workflow Chat distinguishes generic dashboard checkpoints visually from terminal PR approvals tied to reviewed subject evidence.

The Workflow Chat preview exposes the precise PR write target, pinned SHA, operation, review event and body before creation.

Approval previews distinguish channel checkpoints, show missing/disconnected Socket Mode, and prefer the latest probe for app token readiness.

## Review: channel editor state and row identity
Approval destination loads clear bindings/errors on department changes, including
empty scope. Preview clears identity/readiness on connector/admin changes; preserve
abort fencing. Trigger parameter rows use stable local rowId keys; only name/source
are serialized. Production build and tsc --noEmit passed on the combined local
source; no browser or application runtime check performed.

DagApprovalFields adds a localized mode Select (CONTINUATION|INDEPENDENT, independent
default), with current-role and protected-write guidance. Updates canonicalize the
legacy separate_initiator flag. WorkflowChatModal shows proposal checkpoint mode;
DagApprovalsInbox displays the server's frozen mode, defaulting absent legacy data
to Independent. Decision buttons still depend solely on server can_decide/my_vote.


## AI-47 terminal approval locale acceptance
WorkflowApprovalPanel localizes both decision confirmation buttons and formats its expiry in the selected UI locale inside bdi. Displayed-ID fencing and server authority remain unchanged.


## AI-47 workflow and navigation locale completion
AppSidebar and OfficeTopBar use navigation EN/HE copy. Menu, logout and department controls have localized accessible names. The top bar wraps at narrow widths and its clock follows the UI locale. Department selection, membership filtering and logout semantics are unchanged.


RunAuditTimeline exports auditTime for log date/duration presentation (SQLite space-separated timestamps are UTC). StepEventTimeline localizes disclosure/empty-state controls and event times; raw diagnostic content remains unchanged.

SharedWorkspaceFields and SharedVerifierCommand edit the shared target, step roles and deterministic verifier argv. SharedWorkspaceRunEvidence and SharedWorkspaceRecoveryAction render scoped evidence and recovery controls.

CreateWorkflowModal supports inline rendering in Workflows. WorkflowStepsPanel exposes name, description and step cards. Each appended step follows its predecessor by default, with editable Runs after dependencies. Schedule, notifications, skills and detailed step settings are expandable. The diagram is read-only and YAML uses explicit edit/apply. Model validation and optimistic edit revision remain in use.

WorkflowYamlPanel directly edits the complete YAML buffer. Apply validates the text and updates the builder with step aliases, flow dependencies and full definition extension fields. Copy and download use the current buffer.

OfficeTopBar displays the localized AI creation link for canRead users. useWorkflowChat supplies the dedicated page with recovery, job polling, explicit cancellation and inactive creation.

SharedWorkspaceFields types its role selector as RoleChoice, matching the supported role options and change handler.

AI-85 useWorkflowBuilder reuses useRequestGeneration for conversion/generation and
an independent save request channel. Opening/closing the editor, switching workflow
or effective department, and unmounting invalidate pending completions. YAML apply
checks freshness before hydrating any visual state. Superseded conversion/load/
generation failures and finalizers cannot replace current errors or busy state.
Save checks freshness before dispatch and after its response. An already-dispatched
server save may complete after navigation; its stale response cannot close or
replace the newly opened editor. Local runtime verification remains restricted.
AI-85 role editing uses sharedWorkspaceDefinition.setSharedWorkspaceRole. Reselecting
the current role preserves its source_step, command and approval_step. A different
role drops the previous role fields, preserves unrelated params and existing AI
backend, defaults an absent AI backend to claude_code, and removes the backend for
server-owned publish. Removing a role or disabling shared mode removes only
params.shared_workspace and preserves explicit execution_backend configuration.
Backend validation still decides whether the resulting definition can be saved.

RepositoryBranchSelect loads GitHub branch suggestions when focused and supports
manual branch/tag entry or an empty ref. A failed read exposes a retry button.
Changing department, connector or repository resets suggestions and aborts the
previous read. Repository or connector changes clear the old ref. PrEvidence
offers an on-demand PrDiffViewer using UnifiedDiffView for recorded audit or
approval subjects. Changing the evidence target resets the dialog and aborts
its read, as do close and unmount.

`workflows/WorkflowImpact.tsx` renders the scoped PR impact table, aborts
obsolete requests and switches publication window without reloading the page.

`PrImpactReconcile` refreshes a recorded publication and can search the
target branch or validate a full revert SHA. Confirmed per-step and shared
publications expose the action.

`WorkflowRubricFields` edits selected outputs and weighted criteria.
It edits the automatic sampling percentage on the same settings revision.
`WorkflowEvaluations` shows model/rubric cohorts and requests a bounded sample
for up to two revisions.


Mini Chat invalidates selection polling during creation, resets scope-dependent sending/errors, and clears only the selected session. Evaluation sampling aborts its request on unmount; late results cannot update another selection.

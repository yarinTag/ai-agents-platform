# AGENTS.md - Networking & Real-Time Event Services

dagApprovalsApi reads isolated review details by execution and step. Only
the approved boolean and matching evidence_sha256 go to the decision route.

`workflowsApi.ts` adds `getWorkflowResourceLocks`, `retireCleanWorkflowResourceLock`,
`prepareWorkflowInterruptionProposal`, and `reconcileWorkflowInterruption` for
operator resource-lock diagnostics and signed interruption settlement.

`getWorkflowToolOutput` reads a single zero-based saved output page by execution, step and call ID. It accepts an AbortSignal and returns page text, the next page position and a storage truncation indicator.

`sseFrames` parses bounded UTF-8 frames for workflow activity and task traces.
`streamConversationTask` uses authenticated Axios with the selected
`conversation_id` and `Last-Event-ID`. It validates the observed task and
consecutive positions, resumes through display-filtered events, and reports
terminal closure, stale history or revoked access to the drawer.

`eventStream` subscribes to the named `execution.*` activity events,
`agent.thinking`, `agent.blocked`, `task.progress` and approval events.
These frames use the existing sequence tracking and wildcard/specific
subscriptions. Detailed execution text stays on the task and workflow routes.

`workflowSettingsApi` reads and writes `/api/v1/workflows/{workflow_id}/schedule`
with `enabled` and `expected_revision` on writes and the typed schedule DTO on reads.

`streamWorkflowActivity` uses the Axios fetch adapter with the standard
authentication and department headers. It reconnects via `Last-Event-ID`,
validates bounded SSE activity frames and cancels superseded readers.
`cancelWorkflowExecution` and `rerunWorkflowExecution` use the same authenticated
client and accept AbortSignals. The dashboard rerun helper sends the displayed
revision and requests server-local background dispatch.
`getWorkflowStepEvents` sends an exclusive `before` position and the opened
history's `anchor` to the scoped step events endpoint. It accepts a page-specific
AbortSignal.

## 1. Overview & Directory Mission
The `src/services/` directory is the single source of truth for all network communication between the React frontend and the FastAPI backend. It contains the central Axios HTTP client with multi-tenant interceptors ([`api.ts`](api.ts)) and the real-time Server-Sent Events client ([`eventStream.ts`](eventStream.ts)).

---

## 2. Public API facade and shared HTTP transport

`api.ts` is the compatibility entry point used by existing consumers. It re-exports the named/default Axios instance, auth constants, endpoint functions and public types; it contains no endpoint implementations. `httpClient.ts` alone creates Axios and registers interceptors. Domain clients import `httpClient.ts` directly, never the facade or another domain client. This prevents circular dependencies and duplicate interceptor registration.

Implementation ownership (all filenames are under `src/services/`):

| Module | Existing endpoint ownership |
|---|---|
| runtimeApi.ts | Runtime setup, detection and selection |
| agentsApi.ts | Agent CRUD, hierarchy and templates |
| projectsApi.ts | Project CRUD |
| skillsApi.ts | Skill CRUD and plugin scan/config/repositories/content |
| tasksApi.ts | Task CRUD, cancellation, delegation, tree and logs |
| monitoringApi.ts | System statistics, health and recent activity |
| modelsApi.ts | Available model discovery |
| schedulesApi.ts | Schedule CRUD, toggle, trigger and cron validation |
| approvalsApi.ts | Pending approvals, creation and response |
| chatApi.ts | Agent sessions, activation, history, send and clear |
| memoryApi.ts | Project memories and context prompt |
| warRoomApi.ts | Sessions, details, messages and synthesis |
| messagesApi.ts | Agent messages, sending and replies |
| teamsApi.ts | Team listing, creation, dispatch and synthesis |
| filesystemApi.ts | Directory browsing and native folder selection |
| mcpApi.ts | Catalog, connector CRUD/test/tools, permissions, discovery and channel messages |
| workflowsApi.ts | Workflow CRUD, execution, bindings, generation and format conversion |
| organizationApi.ts | Login, registration, invitation acceptance, profile, departments and members |
| capabilitiesApi.ts | Authenticated optional capability report |

`DiscoveredModel` is owned by `src/types/model.ts`; filesystem response types are owned by `src/types/filesystem.ts`. All remain re-exported from `api.ts`. Existing signatures, URLs, payloads, Axios response promises and timeout overrides are retained. This extraction introduces no capability fallback, cache, backend isolation or new routes. The native picker retains its 180,000ms timeout. Endpoint contracts below remain applicable.

`getPlatformCapabilities(signal?: AbortSignal)` GETs `/api/v1/capabilities`, returning `CapabilityReport` from `src/types/capabilities.ts`: `{capabilities: Record<string,{state: CapabilityState, reason: string|null}>}`. States are DISABLED, STARTING, READY, DEGRADED, UNAVAILABLE, STOPPING. It uses the same authenticated transport, supports request cancellation, and is not cached. It supplies availability information, never authorization or provider-connectivity proof. Route gates inspect only their own router key; runtime UNAVAILABLE must not hide persisted task reads. Failure of this report does not block trying a route. Existing 401 handling stays unchanged; network errors and 5xx responses do not cause logout.

### 2.1 Configuration & Interceptors
* Production uses the page origin. Development uses `http://localhost:8000` with a 10,000 ms HTTP timeout.
* **Request Interceptor**:
  * Reads `localStorage.getItem('agents_platform_auth_token')`.
  * If present, injects `config.headers.Authorization = 'Bearer ' + token`.
* **Response Interceptor (401 Handling)**:
  * Catches HTTP 401 Unauthorized responses.
  * Exempts public auth endpoints (`/auth/login`, `/auth/org-register`, `/invitations/accept`).
  * For all protected endpoints, purges cached tokens from `localStorage` and emits `window.dispatchEvent(new CustomEvent('auth:unauthorized'))`.

### 2.2 Typed API Method Directory

#### Authentication & Profiles
* `loginOrganizationUser(data: LoginDto)`: POST `/api/v1/auth/login`
* `registerOrganization(data: RegisterOrgDto)`: POST `/api/v1/auth/org-register`
* `acceptOrgInvitation(data: AcceptInviteDto)`: POST `/api/v1/invitations/accept`
* `getCurrentUserProfile()`: GET `/api/v1/auth/me`

#### Organizations & Departments
* `getDepartments(organization_id?: string)`: GET `/api/v1/departments`
* `createDepartment(data: CreateDepartmentDto)`: POST `/api/v1/departments`
* `getDepartmentMembers(deptId: string)`: GET `/api/v1/departments/{deptId}/members`
* `bulkInviteDepartmentMembers(deptId: string, data: BulkInviteDto)`: POST `/api/v1/departments/{deptId}/members/bulk-invite`
* `removeDepartmentMember(deptId: string, userId: string)`: DELETE `/api/v1/departments/{deptId}/members/{userId}`
* `getOrganizationUsers(orgId: string)`: GET `/api/v1/organizations/{orgId}/users`

#### Autonomous Agents & Roster
* `getAgents()`: GET `/api/v1/agents/`
* `getAgent(id: string)`: GET `/api/v1/agents/{id}/`
* `createAgent(data: AgentCreateDto)`: POST `/api/v1/agents/`
* `updateAgent(id: string, data: AgentUpdateDto)`: PUT `/api/v1/agents/{id}/`
* `deleteAgent(id: string, cascade?: boolean)`: DELETE `/api/v1/agents/{id}/`
* `getAgentChildren(id: string)`: GET `/api/v1/agents/{id}/children/`
* `getAgentHierarchy(id: string)`: GET `/api/v1/agents/{id}/hierarchy/`
* `getEntireHierarchyTree()`: GET `/api/v1/agents/hierarchy/tree`
* `getTemplates(category?: string)`: GET `/api/v1/templates/`
* `instantiateTemplate(templateId: string, data: TemplateInstantiateDto)`: POST `/api/v1/templates/{templateId}/instantiate/`

#### Orchestrated Tasks & Tree
* `getTasks(params?: { agent_id?: string; project_id?: string; status?: string; limit?: number })`: GET `/api/v1/tasks/`
* `getTask(id: string)`: GET `/api/v1/tasks/{id}`
* `createTask(data: TaskCreateDto)`: POST `/api/v1/tasks/`
* `updateTask(id: string, data: Partial<TaskCreateDto>)`: PUT `/api/v1/tasks/{id}`
* `deleteTask(id: string)`: DELETE `/api/v1/tasks/{id}`
* `cancelTask(id: string)`: POST `/api/v1/tasks/{id}/cancel`
* `delegateTask(taskId: string, data: TaskDelegateDto)`: POST `/api/v1/tasks/{taskId}/delegate`
* `getSubtasks(taskId: string)`: GET `/api/v1/tasks/{taskId}/subtasks`
* `getTaskTree(taskId: string)`: GET `/api/v1/tasks/{taskId}/tree`
* `getTaskLogs(id: string)`: GET `/api/v1/tasks/{id}/logs`

#### Skills & Plugins Hub
* `getSkills()`: GET `/api/v1/skills/`
* `getSkill(id: string)`: GET `/api/v1/skills/{id}`
* `createSkill(data: Partial<Skill>)`: POST `/api/v1/skills/`
* `updateSkill(id: string, data: Partial<Skill>)`: PUT `/api/v1/skills/{id}`
* `deleteSkill(id: string)`: DELETE `/api/v1/skills/{id}`
* `scanPlugins(params?: { source_mode?: 'local' | 'git'; git_repo?: string; local_path?: string })`: GET `/api/v1/skills/plugins/scan`
* `getPluginsConfig()`: GET `/api/v1/skills/plugins/config`
* `updatePluginsConfig(data: { source_mode: 'local' | 'git'; git_repo?: string; local_path?: string })`: PUT `/api/v1/skills/plugins/config`
* `getPluginGitRepos(token?: string)`: GET `/api/v1/skills/plugins/git-repos`
* `getPluginSkillContent(path: string)`: GET `/api/v1/skills/plugins/content`

#### Model Context Protocol (MCP) Connectors & Resources
* `getMCPCatalog()`: GET `/api/v1/mcp/catalog`
* `getMCPConnectors()`: GET `/api/v1/mcp/connectors`
* `getMCPConnector(id: string)`: GET `/api/v1/mcp/connectors/{id}`
* `installMCPConnector(data)`: POST `/api/v1/mcp/connectors`
* `updateMCPConnector(id: string, data)`: PUT `/api/v1/mcp/connectors/{id}`
* `deleteMCPConnector(id: string)`: DELETE `/api/v1/mcp/connectors/{id}`
* `testMCPConnector(id: string)`: POST `/api/v1/mcp/connectors/{id}/test`
* `getMCPTools(connectorId: string)`: GET `/api/v1/mcp/connectors/{connectorId}/tools`
* `getMCPPermissions(agentId?: string)`: GET `/api/v1/mcp/permissions`
* `grantMCPPermission(data)`: POST `/api/v1/mcp/permissions/grant`
* `revokeMCPPermission(data)`: POST `/api/v1/mcp/permissions/revoke`
* `discoverMCPResources(provider: string, token?: string, configuration?: any)`: POST `/api/v1/mcp/discover-resources`
* `testChannelMessage(data: { provider: string; channel_id: string; message: string })`: POST `/api/v1/mcp/test-channel-message`

#### Workflows & Channel Bindings
* `getWorkflows()`: GET `/api/v1/workflows/`
* `getWorkflow(id: string)`: GET `/api/v1/workflows/{id}`
* `createWorkflow(data)`: POST `/api/v1/workflows/`
* `updateWorkflow(id: string, data)`: PUT `/api/v1/workflows/{id}`
* `deleteWorkflow(workflowId: string)`: DELETE `/api/v1/workflows/{workflowId}`
* `executeWorkflow(workflowId: string, payload?: Record<string, any>)`: POST `/api/v1/workflows/{workflowId}/execute`
* `bindWorkflowChannel(workflowId: string, data: WorkflowChannelBinding)`: POST `/api/v1/workflows/{workflowId}/channel-binding`
* `unbindWorkflowChannel(workflowId: string)`: DELETE `/api/v1/workflows/{workflowId}/channel-binding`
* `generateWorkflowDefinition(params)`: POST `/api/v1/workflows/generate`
* `convertWorkflowFormat(data)`: POST `/api/v1/workflows/convert-format`

#### Schedules & Approvals
* `getSchedules(params?)`: GET `/api/v1/schedules/`
* `createSchedule(data)`: POST `/api/v1/schedules/`
* `updateSchedule(id: string, data)`: PUT `/api/v1/schedules/{id}`
* `deleteSchedule(id: string)`: DELETE `/api/v1/schedules/{id}`
* `toggleSchedule(id: string, enabled: boolean)`: POST `/api/v1/schedules/{id}/toggle`
* `triggerScheduleNow(id: string)`: POST `/api/v1/schedules/{id}/trigger`
* `validateCronExpression(cron_expression: string)`: POST `/api/v1/schedules/validate`
* `getPendingApprovals(params?)`: GET `/api/v1/approvals/pending`
* `respondToApproval(data: ApprovalResponseDto)`: POST `/api/v1/approvals/respond`

#### Real-Time Chat & Collab
* `getAgentSessions(agentId: string)`: GET `/api/v1/chat/{agentId}/sessions`
* `createAgentSession(agentId: string, data?)`: POST `/api/v1/chat/{agentId}/sessions`
* `activateAgentSession(agentId: string, conversationId: string)`: POST `/api/v1/chat/{agentId}/sessions/{conversationId}/activate`
* `getChatHistory(agentId: string, conversationId?, limit?)`: GET `/api/v1/chat/{agentId}/messages`
* `sendChatMessage(agentId: string, content: string, projectId?, conversationId?)`: POST `/api/v1/chat/{agentId}/messages`
* `clearChatHistory(agentId: string)`: POST `/api/v1/chat/{agentId}/clear`
* `getWarRoomSessions(projectId?)`: GET `/api/v1/war-room/`
* `createWarRoomSession(data: WarRoomCreateDto)`: POST `/api/v1/war-room/`
* `sendWarRoomMessage(sessionId: string, data: WarRoomMessageCreateDto)`: POST `/api/v1/war-room/{sessionId}/messages`
* `synthesizeWarRoomPlan(sessionId: string, synthesized_plan: string)`: POST `/api/v1/war-room/{sessionId}/synthesize`

---

## 3. Real-Time Event Stream (`src/services/eventStream.ts`)

### Scoped resource reads

`resourceLoading.ts:readResource(request, apply, label)` awaits an existing typed request, applies only successful responses and returns `null` on success or a sanitized section-specific unavailable message on failure. It does not create HTTP clients, swallow failures as empty data, cache results or retry writes. Pages and optional component panels can load independent resources concurrently and expose scoped retry states. `pages/resourceLoading.ts` is a compatibility re-export of this one implementation.

### 3.1 Architecture & SSE Invariants
* Connects directly to `/api/v1/events/stream` via the browser's native `EventSource`.
* **Zero Mocking**: Consumes raw platform events emitted by the backend event bus.
* **Sequence Tracking**: Maintains `lastSequence` state and transmits `?after_sequence={N}` upon reconnection to ensure zero dropped messages.
* **Auto-Reconnection**: Reconnects with exponential backoff if the SSE pipe drops.

### 3.2 Event Subscriber Pattern
Components or hooks register typed listeners:
```typescript
import { eventStream, PlatformEventPayload } from '../services/eventStream';

// Subscribe to specific event types
const unsubscribe = eventStream.subscribe('task:completed', (payload: PlatformEventPayload) => {
  console.log('Task completed:', payload.task_id);
});

// Or wildcard subscription
eventStream.subscribe('*', (payload) => { ... });
```

---

## 4. 🔄 Mandatory UI `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> **Every time an API endpoint or SSE event handling logic in `src/services/` is added, modified, or refactored, the developer/agent MUST update this file (`src/services/AGENTS.md`) as part of the same task.**
>
> Checklist on service changes:
> 1. Document new exported API functions and their corresponding HTTP route & method.
> 2. Detail any alterations to request or response interceptors.
> 3. Document any new SSE events or changes to `PlatformEventPayload`.
> 4. Ensure [`dashboard/AGENTS.md`](../../AGENTS.md) is updated if external integration capabilities change.

## Shared resource projections
mcpResources.configuredResourceValues is the single configured-channel/repository projection used by MCP and workflow resource loading. It never invents fallback destinations. resourceLoading.readResource returns an explicit failure separately from an empty success. Existing HTTP wrappers remain the sole endpoint implementations; no tests/build/lint or live request was run.


### Workflow playground
`executeWorkflowPlayground(workflowId, payload: Record<string, unknown>)` POSTs the JSON variables to `/api/v1/workflows/{workflowId}/playground` and returns WorkflowExecution. `getWorkflowExecution` also returns optional `step_runs` with id, step_key, status, input_data, output_data and cost_usd. Existing auth interceptors apply to both requests.

The per-workflow logs page reuses getWorkflow, getWorkflowExecutions(workflowId, 200), and getWorkflowExecution. WorkflowExecution.step_runs also includes agent_id/task_run_id, timestamps, error, task_status and structured events. Detail responses cap persisted events at 500 per step.

## Bounded plugin request cache
requestCache.ts shares in-flight requests and caches successful responses for a caller-supplied TTL, with at most 64 entries. Errors are evicted; invalidated in-flight results cannot reinsert stale entries. scanPlugins caches normalized source requests for 60 seconds; getPluginsConfig for 30 seconds; getPluginGitRepos for 60 seconds. Data stays in memory only. Auth-token changes and 401 responses invalidate plugin entries. updatePluginsConfig invalidates before and after saving. scanPlugins(params, forceRefresh=true) bypasses the client cache and sends refresh=true to bypass the server Git tree cache. Different source parameters and manual repository credentials have separate cache keys. getTasks supports execution_scope and task list DTOs include workflow origin IDs; getRecentActivity accepts the same scope.

## Workflow revisions client contract
PlatformWorkflow includes optional revision. updateWorkflow accepts expected_revision and change_summary in addition to editable fields. getWorkflowRevisions(id, beforeRevision?) GETs `/api/v1/workflows/{id}/revisions` with limit=50 and an exclusive before_revision cursor. WorkflowRevision includes workflow_id, revision, snapshot, changed_fields, actor_id/actor_label, change_summary and created_at. Responses use existing authentication; revision content is not persisted to browser cache.

## Workflow Assistant model generation
api.ts adds typed uncached getAssistantContext/Catalog/Drafts/Draft, validateAssistantProposal, createAssistantGeneration (Idempotency-Key), get/cancelAssistantGeneration and saveAssistantGeneration wrappers under /api/v1/workflow-assistant. types/assistant.ts models proposal, catalog, validation, draft and private generation DTOs. Do not cache catalogs across permission changes.

Draft history is loaded through getAssistantDraftHistory (GET /drafts/{id}/revisions) and displayed as read-only revision snapshots in the proposal panel.

## Model-only YAML authoring and internal MCP
getAssistantWorkflowSchema and validateAssistantYaml wrap /workflow-schema and /validate-yaml. assistant.ts adds WorkflowArtifact (definition_yaml/definition_json/workflow_schema_version/yaml_error), authoring_models, model_id/provider_id and MCP tool_calls. Draft/history/generation API responses expose native artifacts. No source-generation authority is accepted from browser bodies.

Completed generation results may include validation_id: the opaque, generation-scoped server candidate selected by the model. UI preview/save continue using server-produced proposal/YAML artifacts and never send replacement candidate content.


## Incoming master contracts retained in domain clients

`queueApi.ts` owns GET `/api/v1/queue/status`, GET `/api/v1/queue/dlq`, and POST `/api/v1/queue/retry/{messageId}`. QueueStatus is owned by `types/queue.ts` and re-exported through the public facade. Task queries accept execution_scope (`all`/`office`/`workflow`); recent activity accepts the same scope, preserving office origin separation while Tasks defaults to all.

`skillsApi.ts` retains the incoming bounded session-memory requestCache: scan/repositories TTL 60 seconds, configuration TTL 30 seconds, shared pending promises and no failed-response caching. Session changes and protected 401s invalidate plugin entries; saving config invalidates before/after write. `scanPlugins(params, forceRefresh=false)` passes refresh to the server and bypasses the client cache on manual refresh. No catalog data or credentials are written to browser storage.

`workflowsApi.ts` retains expected_revision/change_summary, revision history pagination, production execution use_queue/force_rerun, tool-free playground and scoped execution list/detail. `assistantApi.ts` and `types/assistant.ts` have been removed (2026-10-31). The facade re-exports all active domain clients; only httpClient creates Axios/interceptors. workflowDefinitions.ts supplies shared pure DAG deletion reconciliation without making HTTP calls or granting permissions.

## New workflow chat client
workflowChatApi.ts (re-exported by api.ts) supplies getWorkflowChatContext/startWorkflowChat/getWorkflowChat/cancelWorkflowChat/createWorkflowFromChat for the /api/v1/workflows/ai endpoints. Context/job/request/resource/preview types live in types/workflowChat.ts. No separate HTTP client/interceptor or browser credential/catalog cache is added. Async jobs avoid extending the shared 10-second request timeout.

WorkflowChatJob now includes messages and previous_workflow for authenticated recovery of an existing job; no model request is made during recovery.

executeWorkflow adds a fifth optional background=false argument and includes its query parameter. Existing callers retain queued dispatch by default. The manual Run modal explicitly chooses local background or queue mode.

discoverMCPResources adds optional fourth connectorId and sends connector_id; Telegram requests use a20s client timeout for bounded bot updates. No message is sent during discovery. WorkflowChatContext connectors include execution_supported and agents include connector_tools.

WorkflowExecution adds notification_error?:string|null for the scoped list/detail delivery warning. It is separate from the primary execution error_message and status.

 testChannelMessage accepts optional connector_id and returns provider acknowledgement delivery, delivered_channel_id and provider_message_id. Installed integration sends always pass the selected connector ID.

## Workflow settings and secrets client
`workflowSettingsApi.ts` (re-exported by `api.ts`, together with its DTO types from `types/workflowSettings.ts`) wraps: GET `/api/v1/workflows/{id}/settings` -> `WorkflowSettingsResponse` (`getWorkflowSettings`); PUT `/api/v1/workflows/{id}/settings` with `{ settings: { model?, machine_size, network_allowlist }, expected_revision, change_summary? }` (`updateWorkflowSettings`; 409 stale revision, 400 validation, 403 not manager); PUT `/api/v1/workflows/{id}/secrets/{name}` with exactly one of `{ value }` or `{ external_ref }` -> `WorkflowSecretSummary` (`putWorkflowSecret`; 400 validation, 503 server secret storage not configured); DELETE `/api/v1/workflows/{id}/secrets/{name}` -> 204 (`deleteWorkflowSecret`). Path segments are URI-encoded. `WorkflowSecretWriteRequest` is a union that forbids sending both fields. Responses never contain secret values, and nothing is cached client-side. `modelsApi.ts` adds `getModelTiers()` for GET `/api/v1/models/tiers` (`ModelTierOption` in `types/model.ts`); `DiscoveredModel` gains optional `tier`.


workflowCosts.ts owns CostSummary formatting and unknown-event parsing. It distinguishes Price unavailable, free, estimated, reported and no model usage; displays up to six decimal places (a positive sub-micro-dollar value is shown as <$0.000001), and appends a separately configured reference estimate. No endpoint or network requests in this module. DTO additions in types/mcp.ts: WorkflowExecution.cost_summary and step cost_summary/session_cost_summary. Existing workflow API wrappers need no signature changes. No build/typecheck performed.


Existing getWorkflowChatContext is reused once by useWorkflowResources for all manual step editors. WorkflowChatContext.catalog gains optional workspace_readiness {configured:boolean,errors:string[],verification:configuration_only}; no new endpoint or per-step request. No runtime verification.


WorkflowChannelBinding.notify_mode union adds COMPLETION_ONLY, START_AND_COMPLETE and EACH_STEP. ChatWorkflow.destination adds the canonical optional notify_mode field. Existing service routes/signatures remain compatible. No new requests or tests.

Runtime setup/selection/detection URLs remain unchanged but now scope to the authenticated organization. runtimeApi.ts adds revokeRuntimeCredential(providerId): DELETE /api/v1/runtimes/credentials/{encodedProviderId} -> RuntimeSetupState. Existing facade export applies. No build/typecheck performed.


`getWorkflows(departmentId?: string|null)` now forwards department_id for a selected
department. `getWorkflowExecutions(workflowId?,limit=50,departmentId?:string|null)` forwards
the same query in addition to existing filters. Omitted/null values retain the prior
all-authorized behavior for other consumers; no transport-wide default or authorization
change. Existing backend routes already support these parameters. No runtime checks.


requestScope.ts stores only the current in-memory department; httpClient attaches X-Department-ID
for every request. Stale401 results cannot clear a newer login. eventStream adds department_id to
SSE, resets its cursor on explicit disconnect and reconnects when auth selection changes.
accessPermissions.ts is the pure four-role rank/intersection helper, tested by source-only cases.
Manual plugin repository tokens use POST /mcp/discover-resources bodies without token cache keys;
credential-free GET /skills/plugins/git-repos stays admin-only. No endpoint credential value is
stored in localStorage by these changes. No local application or test execution performed.


workflowApprovals.ts exposes typed getWorkflowApproval(executionId) and decideWorkflowApproval(executionId,approve) via existing auth/department-scoped httpClient; no secret query or transport bypass. types/workflowChat adds human_approval config/readiness and tool_capabilities/server_operations metadata.

## AI-17 governance client
governanceApi.ts (facade re-exported) owns getGovernanceCapabilities, getGovernanceCatalog(departmentId), getCapabilityPolicy(departmentId|null), updateCapabilityPolicy(departmentId|null,document,expectedRevision), getCapabilityPolicyHistory(departmentId). All accept AbortSignal and use the shared authenticated transport; null policy target means organization. Paths are encoded; no new cache/storage or token parameter. types/governance.ts owns policy, descriptor, catalog/decision and safe resource-option DTOs. Exact endpoint contracts: docs/design/capability-policy-editor.md.


## Organization department directory scope (2026-11-07)
getDepartments(organization_id?) explicitly disables X-Department-ID using Axios's false header sentinel. httpClient respects that sentinel instead of injecting the active department; all other requests retain existing header selection. GET /api/v1/departments still applies current backend organization and membership authorization: admins see their full organization directory, non-admins only authorized memberships. Org & Teams Departments & Budgets counts/table and team selectors therefore no longer collapse to the selected header department. No global request-scope mutation, backend permission bypass or cross-tenant access. Static review/diff check only; runtime verification remains unauthorized.


## Explicit department member request scope (2026-11-07)
getDepartmentMembers, bulkInviteDepartmentMembers and removeDepartmentMember send X-Department-ID equal to their target deptId and encode path IDs. httpClient supplies the global selection only when the request has no explicit X-Department-ID header, preserving both a target scope and the false directory sentinel. Current server membership/tenant/admin checks remain unchanged. OrganizationPage clears old members before loading and ignores superseded/unmounted member responses/errors/loading updates. This prevents global header selection from rejecting Org & Teams operations on another authorized department. Static diff review only; no runtime verification performed.

## AI-20 PR scopes and evidence
AI-20: types/mcp WorkflowExecution.step_runs adds optional pr_evidence: Record<string,unknown>[] from the unchanged scoped detail endpoint. workflowApprovals receipt DTO adds optional operation, head_sha, base_sha, audit_id, approved_by, started_at/completed_at to reflect existing backend JSON. Missing legacy fields are supported. No token/transport/cache changes.

channelBindingsApi wraps GET/POST /api/v1/governance/channel-bindings, PUT /{binding_id}/uses and DELETE /{binding_id} with exact department scope, pagination and expected revisions.

channelBindingsApi also wraps GET /catalog for scoped provider descriptors and selectable MCP channel IDs.

Channel binding catalog connector records include channel_labels keyed by exact channel ID.

ChannelBinding includes nullable channel_name for list display.

AI-29 channelIngressApi uses the shared authenticated HTTP client for GET /api/v1/governance/channel-ingress/{connector_id}/diagnostics and POST /api/v1/governance/channel-ingress/{connector_id}/test. Connector IDs are path-encoded and both requests accept abort signals. Diagnostics expose derived endpoint, secret and HTTPS presence, latest verified delivery, event timing/status and bounded verification failures. The test probes local configuration and storage by default. An explicit verify_tls flag checks the server-configured public host certificate without dispatching a provider event.

externalIdentitiesApi.ts wraps scoped connector discovery, personal link listing and unlink, challenge issue/read/confirm, and department list/revoke. Calls accept AbortSignal and derive personal identity exclusively from authenticated server state.

ChannelCatalog provider descriptors include ingress_supported. Ingress provider IDs are open strings from the server.

channelTriggersApi wraps scoped workflow channel-trigger GET, PUT with expected_revision, and POST preview with bounded synthetic event input.

dagApprovalsApi lists paginated department approvals and posts a personal boolean decision with AbortSignal support.

skillsApi.ts keys department plugin configuration and scans separately, sends department_id on config/scan/content, and invalidates caches after PUT /api/v1/skills/plugins/settings. workflowsApi.ts exposes the abortable reliability endpoint with a 24h, 7d or 30d window.

dagApprovalsApi.ts supports abortable pending/history requests for checkpoint and terminal approvals with optional execution ID and cursor.

Approval summaries include an optional Telegram/dashboard decision_source. The editor reuses channel binding pagination, personal identity links and admin ingress diagnostics.

getWorkflow, getWorkflowExecutions and getWorkflowExecution take an optional AbortSignal for cancellable log reads.

`getWorkflowApproval(executionId, approvalId?)` optionally reads a historical round. `decideWorkflowApproval(executionId, approvalId, approve)` supplies `approval_id` with the decision. The API model exposes `position` and `remaining_count`.

DAG and terminal inbox response types support decision_source=slack in addition to telegram and dashboard.

Ingress diagnostics types expose optional socket transport, state and acknowledgment fields.

Channel trigger client types include optional relevance configuration, requires_classification in dry-run output and the recent_classifications diagnostic projection.

Trigger settings include optional sender_ids, cooldown_seconds and max_runs_per_hour. Dry-run request can take a sample sender ID.

The Socket Mode credential readiness field belongs to ingress checks, not per-event records.

dagApprovalsApi.DagApproval adds optional mode CONTINUATION|INDEPENDENT for legacy
server compatibility. workflowChat ApprovalCheckpoint DTO preserves optional mode.
The decision body stays {approve}; no caller policy override, credentials or cache.


workflowCosts.formatCost accepts optional locale (default en); Hebrew presentation labels preserve free, no_usage, unavailable, estimate and reference distinctions without changing numeric amounts. Workflow logs/execution columns pass their selected locale.
An incomplete cost summary displays an unavailable total and a separately
labeled positive `known_cost_usd` subtotal. A reference price remains separate.

reconcileSharedPublication and recoverSharedWorkspace POST to the execution-scoped shared-publication/reconcile and shared-workspace/recover endpoints.

createWorkflow accepts optional initially_active. The manual editor sends false and clients that omit the field keep the API default.
The personal identity challenge DTO supports the optional GitHub `proof_url`
from the existing challenge endpoint.

`getRepositoryBranches` sends the builder's department via `X-Department-ID`.
`getWorkflowPrDiff` sends one execution-bound audit or approval selector.
Both calls use cancellable, authenticated HTTP requests.

`getWorkflowImpact(window, signal)` reads `/api/v1/workflows/metrics/impact`
with cancellation and a typed per-workflow result.

`reconcileWorkflowImpact` submits the exact execution, publication evidence
and optional revert SHA or discovery flag to the guarded reconciliation route.

`workflowEvaluationApi.ts` reads revision cohorts and requests one bounded
evaluation sample with a dedicated timeout.


clearChatHistory(agentId, conversationId) passes conversation_id as a query parameter. Task/workflow SSE uses timeout 0 and cancels rejected response streams. Global eventStream uses fetch with Authorization/X-Department-ID, bounded frame decoding, AbortController and scoped sequence reconnect.

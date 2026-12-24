import { api } from './httpClient';
import type { PlatformWorkflow, WorkflowChannelBinding, WorkflowExecution } from '../types/mcp';

// Workflows & Channel Bindings
export const getWorkflows = (departmentId?: string | null) =>
  api.get<PlatformWorkflow[]>('/api/v1/workflows/', {
    params: departmentId ? { department_id: departmentId } : {},
  });

export const getWorkflow = (id: string, signal?: AbortSignal) =>
  api.get<PlatformWorkflow>(`/api/v1/workflows/${id}`, { signal });

export const updateWorkflow = (id: string, data: Partial<PlatformWorkflow> & {
  expected_revision?: number; change_summary?: string;
}) =>
  api.put<PlatformWorkflow>(`/api/v1/workflows/${id}`, data);

export const getWorkflowRevisions = (id: string, beforeRevision?: number) =>
  api.get<import('../types/mcp').WorkflowRevision[]>(`/api/v1/workflows/${id}/revisions`, {
    params: { limit: 50, before_revision: beforeRevision },
  });

export const bindWorkflowChannel = (workflowId: string, data: WorkflowChannelBinding) =>
  api.post<PlatformWorkflow>(`/api/v1/workflows/${workflowId}/channel-binding`, data);

export const unbindWorkflowChannel = (workflowId: string) =>
  api.delete<PlatformWorkflow>(`/api/v1/workflows/${workflowId}/channel-binding`);

export const deleteWorkflow = (workflowId: string) =>
  api.delete<{ status: string; message: string }>(`/api/v1/workflows/${workflowId}`);

export const executeWorkflow = (
  workflowId: string,
  payload?: Record<string, any>,
  useQueue: boolean = true,
  forceRerun: boolean = false,
  background: boolean = false
) =>
  api.post<WorkflowExecution>(
    `/api/v1/workflows/${workflowId}/execute?use_queue=${useQueue}&force_rerun=${forceRerun}&background=${background}`,
    payload || {}
  );

export const executeWorkflowPlayground = (workflowId: string, payload: Record<string, unknown>) =>
  api.post<WorkflowExecution>(`/api/v1/workflows/${workflowId}/playground`, payload);

export const getWorkflowExecutions = (workflowId?: string, limit: number = 50, departmentId?: string | null, signal?: AbortSignal) => {
  const params = new URLSearchParams();
  if (workflowId) params.append('workflow_id', workflowId);
  if (departmentId) params.append('department_id', departmentId);
  params.append('limit', String(limit));
  return api.get<WorkflowExecution[]>(`/api/v1/workflows/executions?${params.toString()}`, { signal });
};

export const getWorkflowExecution = (executionId: string, signal?: AbortSignal) =>
  api.get<WorkflowExecution>(`/api/v1/workflows/executions/${executionId}`, { signal });

export type WorkflowPrDiffTarget = { executionId: string } & (
  { auditId: string } | { approvalId: string; subjectIndex: number }
);

export interface WorkflowPrDiff {
  files: { path: string; patch: string | null; added_lines: number; removed_lines: number }[];
  partial: boolean;
}

export const getWorkflowPrDiff = (target: WorkflowPrDiffTarget, signal: AbortSignal) =>
  api.get<WorkflowPrDiff>(`/api/v1/workflows/executions/${encodeURIComponent(target.executionId)}/pr-diff`, {
    signal,
    params: 'auditId' in target ? { audit_id: target.auditId } :
      { approval_id: target.approvalId, subject_index: target.subjectIndex },
  });

export const cancelWorkflowExecution = (executionId: string, signal: AbortSignal) =>
  api.post<WorkflowExecution>(`/api/v1/workflows/executions/${encodeURIComponent(executionId)}/cancel`,
    undefined, { signal });

export const rerunWorkflowExecution = (executionId: string, revision: number, signal: AbortSignal) =>
  api.post<WorkflowExecution>(`/api/v1/workflows/executions/${encodeURIComponent(executionId)}/rerun`,
    { expected_revision: revision, use_queue: false }, { signal });

export interface WorkflowStepEventPage {
  events: Array<Record<string, unknown>>;
  before: number | null;
}

export const getWorkflowStepEvents = (
  executionId: string, stepId: string, before: number, anchor: string, signal: AbortSignal,
) => api.get<WorkflowStepEventPage>(
  `/api/v1/workflows/executions/${encodeURIComponent(executionId)}/steps/${encodeURIComponent(stepId)}/events`,
  { params: { before, anchor }, signal },
);

export interface WorkflowToolOutputPage {
  text: string;
  page: number;
  next_page: number | null;
  truncated: boolean;
}

export const getWorkflowToolOutput = (
  executionId: string, stepId: string, callId: string, page: number, signal: AbortSignal,
) => api.get<WorkflowToolOutputPage>(
  `/api/v1/workflows/executions/${encodeURIComponent(executionId)}/steps/${encodeURIComponent(stepId)}/tool-output/${encodeURIComponent(callId)}`,
  { params: { page }, signal },
);

export const reconcileSharedPublication = (executionId: string) =>
  api.post<{ state: 'PUSH_CONFIRMED' | 'PR_CONFIRMED' }>(
    `/api/v1/workflows/executions/${encodeURIComponent(executionId)}/shared-publication/reconcile`
  );

export const recoverSharedWorkspace = (executionId: string) =>
  api.post<{ state: 'RELEASED' }>(
    `/api/v1/workflows/executions/${encodeURIComponent(executionId)}/shared-workspace/recover`
  );

export interface WorkflowQueuedWebhook {
  execution_id: string;
  workflow_id: string;
  workflow_revision: number;
  ready_at: number;
  next_offer_at: number | null;
}

export interface WorkflowResourceLockBlockers {
  active_steps: Array<{ id: string; step_key: string; status: string }>;
  unconfirmed_tasks: Array<{ run_id: string; status: string }>;
  unreleased_workspaces: Array<{ task_id: string; state: string }>;
  active_tool_calls: Array<{ id: string; tool_id: string; status: string }>;
  open_approvals: Array<{ id: string; status: string }>;
  open_sessions: Array<{ id: string; state: string }>;
  unknown_billing_reservations: Array<{ id: string; model: string; state: string; reserved_micros: number }>;
}

export interface WorkflowResourceLockDiagnostic {
  execution_id: string;
  organization_id: string;
  department_id: string;
  resource_key: string;
  workflow_id: string | null;
  workflow_name: string | null;
  workflow_revision: number | null;
  current_workflow_revision?: number | null;
  execution_status: string;
  trigger_type: string | null;
  started_at: string | null;
  completed_at: string | null;
  paused_clean: boolean;
  pre_dispatch_until: number | null;
  ownership_state: string;
  queued_webhooks: WorkflowQueuedWebhook[];
  queued_webhook_count: number;
  blockers: WorkflowResourceLockBlockers;
  missing_evidence: string[];
  can_retire_clean_terminal: boolean;
  can_prepare_recovery: boolean;
}

export interface InterruptionProposalResponse {
  execution_id: string;
  installation: string;
  protocol: string;
  issued: number;
  challenge_nonce: string;
  snapshot_sha256: string;
  tasks: string[];
  proposal_json: string;
}

export const getWorkflowResourceLocks = (departmentId?: string | null, signal?: AbortSignal) =>
  api.get<{ locks: WorkflowResourceLockDiagnostic[]; truncated?: boolean }>('/api/v1/workflows/resource-locks', {
    params: departmentId ? { department_id: departmentId } : {},
    signal,
  });

export const retireCleanWorkflowResourceLock = (executionId: string) =>
  api.post<{ retired: boolean; execution_id: string }>(
    `/api/v1/workflows/executions/${encodeURIComponent(executionId)}/resource-lock/retire-clean`
  );

export const prepareWorkflowInterruptionProposal = (executionId: string, installation: string) =>
  api.post<InterruptionProposalResponse>(
    `/api/v1/workflows/executions/${encodeURIComponent(executionId)}/resource-lock/recovery-proposal`,
    { installation }
  );

export const reconcileWorkflowInterruption = (
  executionId: string,
  proposalJson: string,
  receipt: Record<string, unknown>,
) =>
  api.post<{ reconciled: boolean; execution_id: string; status: string }>(
    `/api/v1/workflows/executions/${encodeURIComponent(executionId)}/resource-lock/reconcile`,
    { proposal_json: proposalJson, receipt }
  );

export const createWorkflow = (data: {
  name: string;
  description?: string;
  department_id?: string;
  definition_yaml?: string;
  definition_json?: string;
  cron_expression?: string;
  webhook_enabled?: boolean;
  initially_active?: boolean;
}) => api.post<PlatformWorkflow>('/api/v1/workflows/', data);

export const generateWorkflowDefinition = (params: {
  prompt?: string;
  template_type?: string;
  name?: string;
  channel_provider?: string;
  channel_id?: string;
  allowed_mcps?: string[];
  skills?: any[];
  target_repo?: string;
}) =>
  api.post<{
    id: string;
    name: string;
    description: string;
    definition_json: string;
    definition_yaml: string;
    steps_count: number;
  }>('/api/v1/workflows/generate', params);

export const convertWorkflowFormat = (data: { yaml_content?: string; json_content?: string }) =>
  api.post<{ yaml_content: string; json_content: string }>('/api/v1/workflows/convert-format', data);


export interface WorkflowReliability {
  window: '24h' | '7d' | '30d';
  trend: { bucket: string; completed: number; failed: number }[];
  workflows: {
    workflow_id: string;
    name: string;
    failed: number;
    failure_rate: number;
    success_rate: number;
    average_duration_seconds: number | null;
    average_cost_usd: number | null;
    last_failed_execution_id: string | null;
    failure_counts: Record<string, number>;
    suggestions: { category: string; message: string }[];
  }[];
}

export const getWorkflowReliability = (window: WorkflowReliability['window'], signal?: AbortSignal) =>
  api.get<WorkflowReliability>('/api/v1/workflows/metrics/reliability', { params: { window }, signal });

export interface WorkflowImpactRow {
  workflow_id: string;
  name: string;
  pull_requests: number;
  merged: number;
  reverted: number;
  open: number;
  closed: number;
  unobserved: number;
  review_comments_observed: number;
  pull_requests_with_observations: number;
  average_time_to_merge_seconds: number | null;
}

export const getWorkflowImpact = (window: WorkflowReliability['window'], signal?: AbortSignal) =>
  api.get<{ window: WorkflowReliability['window']; workflows: WorkflowImpactRow[] }>(
    '/api/v1/workflows/metrics/impact', { params: { window }, signal },
  );

export const reconcileWorkflowImpact = (
  executionId: string, evidenceId: string, revertCandidate?: string, discoverRevert = false,
) =>
  api.post<{
    observations_added: number;
    review_page_partial: boolean;
    revert_verified: boolean | null;
    revert_scan_partial: boolean;
  }>(
    `/api/v1/workflows/executions/${encodeURIComponent(executionId)}/impact/reconcile`,
    { evidence_id: evidenceId, revert_candidate_sha: revertCandidate, discover_revert: discoverRevert },
  );

import { api } from './httpClient';

export type OrchestrationStatus =
  | 'REPORTED'
  | 'TRIAGED'
  | 'RCA_DONE'
  | 'FIX_IN_PROGRESS'
  | 'PR_OPENED'
  | 'VERIFIED'
  | 'WAITING_APPROVAL'
  | 'COMPLETED'
  | 'ESCALATED'
  | 'CANCELLED';

export interface OrchestrationStageSpec {
  name: string;
  workflow_id: string | null;
  workflow_revision: number | null;
  run_status: OrchestrationStatus | null;
  requires_approval: boolean;
  ticket_state_id: string | null;
}

export interface OrchestrationDefinition {
  definition_id: string;
  organization_id: string;
  department_id: string;
  name: string;
  description: string;
  active_revision: number;
  revision: number;
  status: 'ACTIVE' | 'ARCHIVED';
  stages: OrchestrationStageSpec[];
  stages_sha256: string;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface OrchestrationStageLink {
  link_id: string;
  run_id: string;
  stage_index: number;
  stage_name: string;
  workflow_id: string | null;
  workflow_revision: number | null;
  workflow_execution_id: string | null;
  artifact_manifest_sha256: string | null;
  status: string;
  output_summary: Record<string, unknown>;
  created_at: string;
  completed_at: string | null;
}

export interface OrchestrationRun {
  run_id: string;
  organization_id: string;
  department_id: string;
  definition_id: string;
  definition_revision: number;
  idempotency_key: string;
  source_provider: string;
  external_ticket_id: string | null;
  ticket_title: string;
  status: OrchestrationStatus;
  current_stage_index: number;
  current_stage_name: string;
  context: Record<string, unknown>;
  escalation_reason: string | null;
  stage_links: OrchestrationStageLink[];
  definition_stages: OrchestrationStageSpec[];
  definition_stages_sha256: string | null;
  idempotent_replay?: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface CreateDefinitionPayload {
  name: string;
  description?: string;
  stages: Array<Partial<OrchestrationStageSpec> & { name: string }>;
}

export interface ReviseDefinitionPayload {
  expected_revision: number;
  name?: string;
  description?: string;
  stages: Array<Partial<OrchestrationStageSpec> & { name: string }>;
}

export interface CreateRunPayload {
  definition_id: string;
  idempotency_key: string;
  source_provider?: string;
  external_ticket_id?: string | null;
  ticket_title?: string;
  context?: Record<string, unknown>;
  definition_revision?: number;
}

export interface AdvanceRunPayload {
  stage_index: number;
  workflow_execution_id: string;
  outcome: 'SUCCEEDED' | 'FAILED' | 'BUDGET_EXCEEDED';
  artifact_manifest?: Array<Record<string, unknown>>;
  output_summary?: Record<string, unknown>;
}

const ROOT = '/api/v1/orchestrations';

export const orchestrationsApi = {
  listDefinitions: (departmentId: string) =>
    api
      .get<OrchestrationDefinition[]>(`${ROOT}/definitions`, { params: { department_id: departmentId } })
      .then((r) => r.data),

  createDefinition: (departmentId: string, payload: CreateDefinitionPayload) =>
    api
      .post<OrchestrationDefinition>(`${ROOT}/definitions`, payload, { params: { department_id: departmentId } })
      .then((r) => r.data),

  reviseDefinition: (departmentId: string, definitionId: string, payload: ReviseDefinitionPayload) =>
    api
      .post<OrchestrationDefinition>(
        `${ROOT}/definitions/${encodeURIComponent(definitionId)}/revisions`,
        payload,
        { params: { department_id: departmentId } }
      )
      .then((r) => r.data),

  listRuns: (departmentId: string, status?: OrchestrationStatus) =>
    api
      .get<OrchestrationRun[]>(`${ROOT}/runs`, {
        params: status ? { department_id: departmentId, status } : { department_id: departmentId },
      })
      .then((r) => r.data),

  getRun: (departmentId: string, orchestrationRunId: string) =>
    api
      .get<OrchestrationRun>(`${ROOT}/runs/${encodeURIComponent(orchestrationRunId)}`, {
        params: { department_id: departmentId },
      })
      .then((r) => r.data),

  createRun: (departmentId: string, payload: CreateRunPayload) =>
    api
      .post<OrchestrationRun>(`${ROOT}/runs`, payload, { params: { department_id: departmentId } })
      .then((r) => r.data),

  advanceRun: (departmentId: string, orchestrationRunId: string, payload: AdvanceRunPayload) =>
    api
      .post<OrchestrationRun>(
        `${ROOT}/runs/${encodeURIComponent(orchestrationRunId)}/advance`,
        payload,
        { params: { department_id: departmentId } }
      )
      .then((r) => r.data),

  approveRun: (departmentId: string, orchestrationRunId: string) =>
    api
      .post<OrchestrationRun>(
        `${ROOT}/runs/${encodeURIComponent(orchestrationRunId)}/approve`,
        {},
        { params: { department_id: departmentId } }
      )
      .then((r) => r.data),

  cancelRun: (departmentId: string, orchestrationRunId: string, reason = '') =>
    api
      .post<OrchestrationRun>(
        `${ROOT}/runs/${encodeURIComponent(orchestrationRunId)}/cancel`,
        { reason },
        { params: { department_id: departmentId } }
      )
      .then((r) => r.data),
};

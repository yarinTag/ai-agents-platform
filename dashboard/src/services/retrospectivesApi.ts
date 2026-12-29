import { api } from './httpClient';

export type RetrospectiveSourceKind =
  | 'PR_REVERT'
  | 'PR_REVIEW'
  | 'REGRESSION_FAILURE'
  | 'WORKFLOW_FAILURE';

export type RetrospectiveTargetKind = 'MEMORY' | 'SKILL';

export type RetrospectiveStatus = 'PROPOSED' | 'APPROVED' | 'REJECTED' | 'EXPIRED';

export interface RetrospectiveProposal {
  proposal_id: string;
  run_id: string;
  organization_id: string;
  department_id: string;
  source_kind: RetrospectiveSourceKind;
  source_id: string;
  fingerprint_sha256: string;
  evidence_sha256: string;
  evidence_summary: Record<string, unknown>;
  target_kind: RetrospectiveTargetKind;
  target_ref: string | null;
  proposed_diff: Record<string, unknown>;
  status: RetrospectiveStatus;
  created_by: string;
  reviewed_by: string | null;
  review_note: string | null;
  promoted_memory_id: string | null;
  created_at: string;
  reviewed_at: string | null;
  deduplicated?: boolean;
  promotion?: Record<string, unknown>;
}

export interface TriggerRetrospectivePayload {
  source_kind: RetrospectiveSourceKind;
  source_id: string;
  evidence_payload: Record<string, unknown>;
  target_kind?: RetrospectiveTargetKind;
  target_ref?: string | null;
  max_budget_usd?: number;
}

const ROOT = '/api/v1/retrospectives';

export const retrospectivesApi = {
  listProposals: (departmentId: string, status?: RetrospectiveStatus, limit = 50) =>
    api
      .get<RetrospectiveProposal[]>(`${ROOT}/proposals`, {
        params: {
          department_id: departmentId,
          ...(status ? { status } : {}),
          limit,
        },
      })
      .then((r) => r.data),

  getProposal: (departmentId: string, proposalId: string) =>
    api
      .get<RetrospectiveProposal>(`${ROOT}/proposals/${encodeURIComponent(proposalId)}`, {
        params: { department_id: departmentId },
      })
      .then((r) => r.data),

  triggerRetrospective: (departmentId: string, payload: TriggerRetrospectivePayload) =>
    api
      .post<{ run: Record<string, unknown>; proposal: RetrospectiveProposal }>(`${ROOT}/trigger`, payload, {
        params: { department_id: departmentId },
      })
      .then((r) => r.data),

  approveProposal: (departmentId: string, proposalId: string, reviewNote?: string) =>
    api
      .post<RetrospectiveProposal>(
        `${ROOT}/proposals/${encodeURIComponent(proposalId)}/approve`,
        reviewNote ? { review_note: reviewNote } : {},
        { params: { department_id: departmentId } }
      )
      .then((r) => r.data),

  rejectProposal: (departmentId: string, proposalId: string, reviewNote?: string) =>
    api
      .post<RetrospectiveProposal>(
        `${ROOT}/proposals/${encodeURIComponent(proposalId)}/reject`,
        reviewNote ? { review_note: reviewNote } : {},
        { params: { department_id: departmentId } }
      )
      .then((r) => r.data),
};

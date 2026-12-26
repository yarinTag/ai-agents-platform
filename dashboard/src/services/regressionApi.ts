import { api } from './httpClient';

export interface RegressionRevision {
  organization_id: string;
  department_id: string;
  kind: 'suite' | 'environment' | 'dataset' | 'impact_mapping';
  object_id: string;
  revision: number;
  schema_version: number;
  definition: Record<string, unknown>;
  definition_sha256: string;
  actor_id: string;
  created_at: string;
}

export interface RegressionRun {
  run_id: string;
  suite_id: string;
  suite_revision: number;
  environment_id: string;
  environment_revision: number;
  plan_id: string;
  plan_sha256: string;
  initiator_id: string;
  target_commit: string;
  trigger_type: string;
  selected_cases: string[];
  status: string;
  verdict: string | null;
  blocked_reason: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface RegressionAttempt {
  attempt_id: string;
  attempt_no: number;
  verdict: string;
  exit_code: number | null;
  cleanup_confirmed: boolean;
  uncertain_effect: boolean;
  duration_ms: number | null;
  assertions: { assertion_id: string; status: string; reason?: string }[];
}

export interface RegressionCaseRun {
  case_run_id: string;
  case_key: string;
  adapter: string;
  state: string;
  final_verdict: string | null;
  attempt_count: number;
  blocked_reason: string | null;
  attempts: RegressionAttempt[];
}

export interface RegressionBaseline {
  baseline_id: string;
  suite_id: string;
  suite_revision: number;
  environment_id: string;
  environment_revision: number;
  source_run_id: string;
  target_commit: string;
  cohort_sha256: string;
  approved_by: string;
  notes: string;
  created_at: string;
}

export interface RegressionTriageItem {
  triage_id: string;
  run_id: string;
  case_key: string;
  fingerprint_sha256: string;
  role: string;
  status: string;
  proposal: Record<string, unknown>;
  budget_cap_usd: number;
  pr_url: string | null;
  created_at: string;
}

const ROOT = '/api/v1/regression';

export const regressionApi = {
  listSuites: (departmentId: string, limit = 25, offset = 0) =>
    api.get<RegressionRevision[]>(`${ROOT}/suites`, { params: { department_id: departmentId, limit, offset } }).then((r) => r.data),

  listEnvironments: (departmentId: string, limit = 25, offset = 0) =>
    api.get<RegressionRevision[]>(`${ROOT}/environments`, { params: { department_id: departmentId, limit, offset } }).then((r) => r.data),

  listDatasets: (departmentId: string, limit = 25, offset = 0) =>
    api.get<RegressionRevision[]>(`${ROOT}/datasets`, { params: { department_id: departmentId, limit, offset } }).then((r) => r.data),

  listImpactMappings: (departmentId: string, limit = 25, offset = 0) =>
    api.get<RegressionRevision[]>(`${ROOT}/impact-mappings`, { params: { department_id: departmentId, limit, offset } }).then((r) => r.data),

  listRuns: (departmentId: string, suiteId?: string, limit = 25, offset = 0) =>
    api
      .get<RegressionRun[]>(`${ROOT}/runs`, {
        params: { department_id: departmentId, ...(suiteId ? { suite_id: suiteId } : {}), limit, offset },
      })
      .then((r) => r.data),

  getRun: (departmentId: string, runId: string) =>
    api.get<RegressionRun>(`${ROOT}/runs/${runId}`, { params: { department_id: departmentId } }).then((r) => r.data),

  listRunCases: (departmentId: string, runId: string) =>
    api.get<RegressionCaseRun[]>(`${ROOT}/runs/${runId}/cases`, { params: { department_id: departmentId } }).then((r) => r.data),

  admitRun: (departmentId: string, suiteId: string, payload: Record<string, unknown>, idempotencyKey: string) =>
    api
      .post<RegressionRun>(`${ROOT}/suites/${suiteId}/runs`, payload, {
        params: { department_id: departmentId },
        headers: { 'Idempotency-Key': idempotencyKey },
      })
      .then((r) => r.data),

  cancelRun: (departmentId: string, runId: string, reason?: string) =>
    api
      .post<RegressionRun>(`${ROOT}/runs/${runId}/cancel`, null, {
        params: { department_id: departmentId, ...(reason ? { reason } : {}) },
      })
      .then((r) => r.data),

  rerun: (departmentId: string, runId: string, idempotencyKey: string) =>
    api
      .post<RegressionRun>(`${ROOT}/runs/${runId}/rerun`, null, {
        params: { department_id: departmentId },
        headers: { 'Idempotency-Key': idempotencyKey },
      })
      .then((r) => r.data),

  listBaselines: (departmentId: string, suiteId: string) =>
    api.get<RegressionBaseline[]>(`${ROOT}/suites/${suiteId}/baselines`, { params: { department_id: departmentId } }).then((r) => r.data),

  listComparisons: (departmentId: string, runId: string) =>
    api.get<Record<string, unknown>[]>(`${ROOT}/runs/${runId}/comparisons`, { params: { department_id: departmentId } }).then((r) => r.data),

  getQualityGate: (departmentId: string, runId: string) =>
    api.get<Record<string, unknown>>(`${ROOT}/runs/${runId}/quality-gate`, { params: { department_id: departmentId } }).then((r) => r.data),

  listWaivers: (departmentId: string, runId: string) =>
    api.get<Record<string, unknown>[]>(`${ROOT}/runs/${runId}/waivers`, { params: { department_id: departmentId } }).then((r) => r.data),

  listTriage: (departmentId: string, runId: string) =>
    api.get<RegressionTriageItem[]>(`${ROOT}/runs/${runId}/triage`, { params: { department_id: departmentId } }).then((r) => r.data),

  requestTriage: (departmentId: string, runId: string, payload: { case_key: string; role: string; max_cycles: number; budget_cap_usd: number }) =>
    api.post<RegressionTriageItem>(`${ROOT}/runs/${runId}/triage`, payload, { params: { department_id: departmentId } }).then((r) => r.data),
};

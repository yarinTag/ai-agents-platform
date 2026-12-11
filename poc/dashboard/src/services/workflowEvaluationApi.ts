import { api } from './httpClient';

export interface EvaluationRevision {
  workflow_revision: number;
  rubric_sha256: string;
  eligible_runs: number;
}

export interface EvaluationGroup {
  workflow_revision: number;
  rubric_sha256: string;
  provider: string;
  model: string;
  scored: number;
  failed: number;
  running: number;
  mean_score: number | null;
}

export interface EvaluationComparison {
  revisions: EvaluationRevision[];
  groups: EvaluationGroup[];
}

const evaluationPath = (id: string) => `/api/v1/workflows/${encodeURIComponent(id)}/online-evaluations`;

export const getWorkflowEvaluations = (id: string, signal?: AbortSignal) =>
  api.get<EvaluationComparison>(evaluationPath(id), { signal });

export const sampleWorkflowEvaluations = (id: string, revisions: number[], sampleSize: number, signal?: AbortSignal) =>
  api.post<{ scored: number; existing: number; failed: number; ineligible: number }>(
    evaluationPath(id), { revisions, sample_size: sampleSize }, { signal, timeout: 240000 },
  );

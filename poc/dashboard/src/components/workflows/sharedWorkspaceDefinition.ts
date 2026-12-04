import type { WorkflowStep } from './workflowBuilderTypes';

export function removeSharedWorkspaceRole(step: WorkflowStep): WorkflowStep {
  if (!step.params?.shared_workspace) return step;
  const params = { ...step.params };
  delete params.shared_workspace;
  delete params.execution_backend;
  return { ...step, params };
}

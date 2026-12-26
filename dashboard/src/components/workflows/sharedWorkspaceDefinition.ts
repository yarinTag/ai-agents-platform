import type { SharedWorkspaceRole, WorkflowStep } from './workflowBuilderTypes';

export function setSharedWorkspaceRole(step: WorkflowStep, role: SharedWorkspaceRole): WorkflowStep {
  if (step.params?.shared_workspace?.role === role) return step;
  const params: NonNullable<WorkflowStep['params']> = { ...step.params, shared_workspace: { role } };
  if (role === 'publish') delete params.execution_backend;
  else params.execution_backend ??= 'claude_code';
  return { ...step, params };
}

export function removeSharedWorkspaceRole(step: WorkflowStep): WorkflowStep {
  if (!step.params?.shared_workspace) return step;
  const params = { ...step.params };
  delete params.shared_workspace;
  return { ...step, params };
}

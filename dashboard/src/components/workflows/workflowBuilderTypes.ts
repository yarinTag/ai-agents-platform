import type { PlatformWorkflow } from '../../types/mcp';

export interface RepositoryWorkspaceConfig {
  connector_id: string;
  repository: string;
  mode: 'read' | 'write';
  ref?: string | null;
  pr_title?: string | null;
}

export interface SharedRepositoryWorkspace {
  version: 1;
  connector_id: string;
  repository: string;
  ref?: string | null;
}

export type SharedWorkspaceRole = 'edit' | 'verify' | 'publish';

export interface DagApprovalPolicy {
  mode?: 'CONTINUATION' | 'INDEPENDENT';
  separate_initiator?: true;
  approver_roles?: ('OPERATOR' | 'MANAGER' | 'ORG_ADMIN')[];
  timeout_seconds?: number;
  quorum?: number;
  channel_binding_id?: string;
  summary_step?: string;
}

export interface WorkflowStep {
  key: string;
  name: string;
  agent_id: string;
  prompt_template: string;
  depends_on: string[];
  condition?: string | null;
  type?: 'script.run' | 'agent.session' | 'git.clone';
  timeout_seconds?: number;
  max_retries?: number;
  retry_backoff_seconds?: number;
  allow_failure?: boolean;
  mcp_servers?: string[];
  skills?: string[];
  params?: { agent_domain_id?: string; workspace?: RepositoryWorkspaceConfig; required_outcome?: 'pull_request';
    script?: { interpreter: 'bash' | 'python'; path: string; args?: string[]; success_exit_codes?: number[];
      dependency_cache?: { kind: 'npm' | 'python'; lockfile?: string } };
    session?: ({ provider?: 'slack'; binding_id: string; thread_ts: string }
      | { provider: 'github'; connector_id: string; repository_id: number; pull_number: number })
      & { timeout_seconds?: number; max_turns?: number };
    repos?: {
      alias: string;
      provider?: 'github' | 'gitlab';
      connector_id: string;
      repository: string;
      project_id?: number;
      ref?: string;
      depth?: number;
      single_branch?: boolean;
      sparse_paths?: string[];
      submodules?: boolean;
      submodule_paths?: Record<string, string>;
    }[];
    checkout_sources?: { step: string; repository: string };
    shared_workspace?: { role: SharedWorkspaceRole; source_step?: string; command?: string[]; approval_step?: string };
    agentId?: string; dag_approval?: DagApprovalPolicy; [key: string]: unknown };
}

export interface AttachedSkill {
  id: string;
  name: string;
  source: string; // 'git' | 'local' | 'builtin' | 'custom'
  location?: string; // Git repo url or local directory/file path
  description?: string;
  content?: string;
}

export interface CreateWorkflowModalProps {
  open: boolean;
  inline?: boolean;
  onClose: () => void;
  onSuccess: (workflow: PlatformWorkflow) => void;
  defaultChannelProvider?: string;
  defaultChannelId?: string;
  departmentId?: string;
  workflow?: PlatformWorkflow | null;
}


import { api } from './httpClient';

export interface MachineProfileSummary {
  name: string;
  cpu: string;
  memory: string;
  status: string;
}

export interface AgentDomainSummary {
  domain_id: string;
  agent_id: string;
  project_id: string | null;
  name: string;
  status: 'ACTIVE' | 'FROZEN';
  head_version: number;
  writer_epoch: number;
  writer_active: boolean;
  active_writer_attempt_id: string | null;
  quarantined_versions: number;
  updated_at: string;
}

export interface AgentDomainVersion {
  domain_id: string;
  version: number;
  base_version: number;
  attempt_id: string;
  manifest_sha256: string;
  promoted_by: string;
  quarantined: boolean;
  quarantine_reason: string | null;
  created_at: string;
}

const ROOT = '/api/v1/agent-environments';

export const agentEnvironmentsApi = {
  createDomain: (departmentId: string, agentId: string, name: string) =>
    api.post<AgentDomainSummary>(`${ROOT}/domains`, { agent_id: agentId, name },
      { params: { department_id: departmentId } }).then(r => r.data),

  getProfiles: () =>
    api.get<{ configured: boolean; profiles: MachineProfileSummary[] }>(`${ROOT}/profiles`).then((r) => r.data),

  listDomains: (departmentId: string) =>
    api.get<AgentDomainSummary[]>(`${ROOT}/domains`, { params: { department_id: departmentId } }).then((r) => r.data),

  listVersions: (departmentId: string, domainId: string) =>
    api
      .get<AgentDomainVersion[]>(`${ROOT}/domains/${encodeURIComponent(domainId)}/versions`, {
        params: { department_id: departmentId },
      })
      .then((r) => r.data),

  setFrozen: (departmentId: string, domainId: string, frozen: boolean) =>
    api
      .post<AgentDomainSummary>(
        `${ROOT}/domains/${encodeURIComponent(domainId)}/freeze`,
        { frozen },
        { params: { department_id: departmentId } }
      )
      .then((r) => r.data),

  quarantineVersion: (departmentId: string, domainId: string, version: number, reason: string) =>
    api
      .post(
        `${ROOT}/domains/${encodeURIComponent(domainId)}/versions/${version}/quarantine`,
        { reason },
        { params: { department_id: departmentId } }
      )
      .then((r) => r.data),
};

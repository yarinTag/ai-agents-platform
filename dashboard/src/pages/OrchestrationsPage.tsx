import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, Button, Card, Drawer, Empty, Select, Space, Steps, Table, Tabs, Tag, Typography, message } from 'antd';
import {
  ApartmentOutlined,
  CheckOutlined,
  CloseOutlined,
  LinkOutlined,
  ReloadOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import { useAuth } from '../context/AuthContext';
import { usePermissions } from '../hooks/usePermissions';
import { useTranslation } from '../i18n';
import {
  orchestrationsApi,
  OrchestrationDefinition,
  OrchestrationRun,
  OrchestrationStageLink,
  OrchestrationStatus,
} from '../services/orchestrationsApi';

const PIPELINE_ORDER: OrchestrationStatus[] = [
  'REPORTED',
  'TRIAGED',
  'RCA_DONE',
  'FIX_IN_PROGRESS',
  'PR_OPENED',
  'VERIFIED',
  'COMPLETED',
];

const ALL_STATUSES: OrchestrationStatus[] = [
  ...PIPELINE_ORDER,
  'WAITING_APPROVAL',
  'ESCALATED',
  'CANCELLED',
];

const STATUS_COLORS: Record<OrchestrationStatus, string> = {
  REPORTED: 'default',
  TRIAGED: 'cyan',
  RCA_DONE: 'geekblue',
  FIX_IN_PROGRESS: 'processing',
  PR_OPENED: 'purple',
  VERIFIED: 'lime',
  WAITING_APPROVAL: 'warning',
  COMPLETED: 'success',
  ESCALATED: 'error',
  CANCELLED: 'default',
};

const TERMINAL_STATUSES = new Set<OrchestrationStatus>(['COMPLETED', 'CANCELLED']);

const DARK_SURFACE_STYLE: React.CSSProperties = {
  background: 'rgba(15, 23, 42, 0.78)',
  border: '1px solid rgba(56, 189, 248, 0.2)',
  borderRadius: 10,
};

function buildStageSteps(run: OrchestrationRun) {
  const linkByIdx = new Map<number, OrchestrationStageLink>();
  for (const link of run.stage_links || []) {
    linkByIdx.set(link.stage_index, link);
  }
  return (run.definition_stages || []).map((stage, idx) => {
    const link = linkByIdx.get(idx);
    let stepStatus: 'wait' | 'process' | 'finish' | 'error' = 'wait';
    if (link?.status === 'SUCCEEDED' || (run.status === 'COMPLETED' && idx <= run.current_stage_index)) {
      stepStatus = 'finish';
    } else if (link?.status === 'FAILED' || link?.status === 'BUDGET_EXCEEDED' || (run.status === 'ESCALATED' && idx === run.current_stage_index)) {
      stepStatus = 'error';
    } else if (idx === run.current_stage_index && !TERMINAL_STATUSES.has(run.status)) {
      stepStatus = 'process';
    } else if (idx < run.current_stage_index) {
      stepStatus = 'finish';
    }
    return {
      title: stage.name,
      description: link?.workflow_execution_id ? link.workflow_execution_id.slice(0, 12) : stage.workflow_id || undefined,
      status: stepStatus,
    };
  });
}

const OrchestrationsPage: React.FC = () => {
  const { t } = useTranslation();
  const { activeDepartmentId, user } = useAuth();
  const permissions = usePermissions();

  const [definitions, setDefinitions] = useState<OrchestrationDefinition[]>([]);
  const [runs, setRuns] = useState<OrchestrationRun[]>([]);
  const [statusFilter, setStatusFilter] = useState<OrchestrationStatus | 'ALL'>('ALL');
  const [selectedRun, setSelectedRun] = useState<OrchestrationRun | null>(null);
  const [loading, setLoading] = useState(false);

  const statusLabel = useCallback(
    (status: OrchestrationStatus) => t(`orchestrations.status${status}`, undefined, status.replace(/_/g, ' ')),
    [t]
  );

  const loadAll = useCallback(async () => {
    if (!activeDepartmentId) return;
    setLoading(true);
    try {
      const filter = statusFilter === 'ALL' ? undefined : statusFilter;
      const [defs, runList] = await Promise.all([
        orchestrationsApi.listDefinitions(activeDepartmentId),
        orchestrationsApi.listRuns(activeDepartmentId, filter),
      ]);
      setDefinitions(defs);
      setRuns(runList);
      setSelectedRun((prev) => (prev ? runList.find((r) => r.run_id === prev.run_id) || null : null));
    } catch {
      setDefinitions([]);
      setRuns([]);
      message.error(t('orchestrations.loadFailed', undefined, 'Failed to load orchestrations'));
    } finally {
      setLoading(false);
    }
  }, [activeDepartmentId, statusFilter, t]);

  useEffect(() => {
    setSelectedRun(null);
    void loadAll();
  }, [activeDepartmentId, user?.id, loadAll]);

  const handleApprove = async (run: OrchestrationRun) => {
    if (!activeDepartmentId) return;
    try {
      const updated = await orchestrationsApi.approveRun(activeDepartmentId, run.run_id);
      message.success(t('orchestrations.approvedSuccess', undefined, 'Stage approved and run resumed'));
      setSelectedRun(updated);
      void loadAll();
    } catch {
      message.error(t('orchestrations.actionFailed', undefined, 'Orchestration action failed'));
    }
  };

  const handleCancel = async (run: OrchestrationRun) => {
    if (!activeDepartmentId) return;
    try {
      const updated = await orchestrationsApi.cancelRun(activeDepartmentId, run.run_id, 'Cancelled from dashboard');
      message.success(t('orchestrations.cancelledSuccess', undefined, 'Orchestration run cancelled'));
      setSelectedRun(updated);
      void loadAll();
    } catch {
      message.error(t('orchestrations.actionFailed', undefined, 'Orchestration action failed'));
    }
  };

  const statusOptions = useMemo(
    () => [
      { value: 'ALL', label: t('orchestrations.allStatuses', undefined, 'All Statuses') },
      ...ALL_STATUSES.map((s) => ({ value: s, label: statusLabel(s) })),
    ],
    [statusLabel, t]
  );

  if (!activeDepartmentId) {
    return (
      <Alert
        type="info"
        showIcon
        title={t('orchestrations.selectDepartment', undefined, 'Select a department to view cross-workflow orchestrations.')}
      />
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
        <Space>
          <ApartmentOutlined style={{ fontSize: 22, color: '#38bdf8' }} />
          <div>
            <Typography.Title level={4} style={{ margin: 0 }}>
              {t('orchestrations.title', undefined, 'SDLC Orchestrations')}
            </Typography.Title>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {t('orchestrations.subtitle', undefined, 'Cross-workflow pipelines linked to Jira and Linear tickets with approval gates')}
            </Typography.Text>
          </div>
        </Space>
        <Space>
          <Select<OrchestrationStatus | 'ALL'>
            style={{ width: 190 }}
            value={statusFilter}
            onChange={setStatusFilter}
            options={statusOptions}
            aria-label={t('orchestrations.filterStatus', undefined, 'Filter by status')}
          />
          <Button icon={<ReloadOutlined />} onClick={() => void loadAll()} loading={loading}>
            {t('orchestrations.refresh', undefined, 'Refresh')}
          </Button>
        </Space>
      </div>

      <Card size="small" style={DARK_SURFACE_STYLE}>
        <Space size={[6, 6]} wrap>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {t('orchestrations.pipelineLegend', undefined, 'Pipeline:')}
          </Typography.Text>
          {PIPELINE_ORDER.map((st, i) => (
            <React.Fragment key={st}>
              <Tag color={STATUS_COLORS[st]} style={{ margin: 0 }}>{statusLabel(st)}</Tag>
              {i < PIPELINE_ORDER.length - 1 && <Typography.Text type="secondary">→</Typography.Text>}
            </React.Fragment>
          ))}
          <Typography.Text type="secondary">/</Typography.Text>
          <Tag color={STATUS_COLORS.ESCALATED} style={{ margin: 0 }}>{statusLabel('ESCALATED')}</Tag>
        </Space>
      </Card>

      <Tabs
        defaultActiveKey="runs"
        items={[
          {
            key: 'runs',
            label: t('orchestrations.tabRuns', undefined, 'Pipeline Runs'),
            children: (
              <Card size="small" style={DARK_SURFACE_STYLE}>
                {runs.length === 0 && !loading ? (
                  <Empty description={t('orchestrations.noRuns', undefined, 'No orchestration runs found in this department')} />
                ) : (
                  <Table<OrchestrationRun>
                    rowKey="run_id"
                    size="small"
                    loading={loading}
                    dataSource={runs}
                    pagination={{ pageSize: 10 }}
                    expandable={{
                      expandedRowRender: (run) => (
                        <div style={{ padding: '8px 12px', background: 'rgba(2, 6, 23, 0.55)', borderRadius: 8 }}>
                          <Steps size="small" items={buildStageSteps(run)} />
                          {run.escalation_reason && (
                            <Alert
                              style={{ marginTop: 10 }}
                              type="error"
                              showIcon
                              icon={<WarningOutlined />}
                              title={`${t('orchestrations.escalationReason', undefined, 'Escalation reason')}: ${run.escalation_reason}`}
                            />
                          )}
                        </div>
                      ),
                    }}
                    columns={[
                      {
                        title: t('orchestrations.colTicket', undefined, 'Ticket'),
                        render: (_, r) => (
                          <div>
                            <Typography.Text strong>{r.external_ticket_id || r.run_id}</Typography.Text>
                            {r.ticket_title && (
                              <Typography.Text type="secondary" style={{ display: 'block', fontSize: 12 }}>
                                {r.ticket_title}
                              </Typography.Text>
                            )}
                          </div>
                        ),
                      },
                      {
                        title: t('orchestrations.colProvider', undefined, 'Source'),
                        dataIndex: 'source_provider',
                        render: (p: string) => <Tag color={p === 'jira' ? 'blue' : p === 'linear' ? 'purple' : 'default'}>{p.toUpperCase()}</Tag>,
                      },
                      {
                        title: t('orchestrations.colStatus', undefined, 'Status'),
                        dataIndex: 'status',
                        render: (st: OrchestrationStatus) => <Tag color={STATUS_COLORS[st]}>{statusLabel(st)}</Tag>,
                      },
                      {
                        title: t('orchestrations.colStage', undefined, 'Current Stage'),
                        render: (_, r) => (
                          <Tag color="cyan">
                            {r.current_stage_index + 1}/{Math.max(1, r.definition_stages.length)} · {r.current_stage_name}
                          </Tag>
                        ),
                      },
                      {
                        title: t('orchestrations.colRevision', undefined, 'Revision'),
                        dataIndex: 'definition_revision',
                        render: (rev: number) => <code>r{rev}</code>,
                      },
                      {
                        title: t('orchestrations.colUpdated', undefined, 'Updated'),
                        dataIndex: 'updated_at',
                        render: (iso: string) => <code>{iso.slice(0, 19).replace('T', ' ')}</code>,
                      },
                      {
                        title: t('orchestrations.colActions', undefined, 'Actions'),
                        render: (_, r) => (
                          <Space size="small">
                            <Button size="small" icon={<LinkOutlined />} onClick={() => setSelectedRun(r)}>
                              {t('orchestrations.inspect', undefined, 'Details')}
                            </Button>
                            {permissions.canManage && r.status === 'WAITING_APPROVAL' && (
                              <Button
                                size="small"
                                type="primary"
                                icon={<CheckOutlined />}
                                onClick={() => void handleApprove(r)}
                              >
                                {t('orchestrations.approve', undefined, 'Approve')}
                              </Button>
                            )}
                            {permissions.canOperate && !TERMINAL_STATUSES.has(r.status) && (
                              <Button
                                size="small"
                                danger
                                icon={<CloseOutlined />}
                                onClick={() => void handleCancel(r)}
                              >
                                {t('orchestrations.cancel', undefined, 'Cancel')}
                              </Button>
                            )}
                          </Space>
                        ),
                      },
                    ]}
                  />
                )}
              </Card>
            ),
          },
          {
            key: 'definitions',
            label: t('orchestrations.tabDefinitions', undefined, 'Definitions'),
            children: (
              <Card size="small" style={DARK_SURFACE_STYLE}>
                {definitions.length === 0 && !loading ? (
                  <Empty description={t('orchestrations.noDefinitions', undefined, 'No orchestration definitions in this department')} />
                ) : (
                  <Table<OrchestrationDefinition>
                    rowKey="definition_id"
                    size="small"
                    loading={loading}
                    dataSource={definitions}
                    pagination={false}
                    columns={[
                      { title: t('orchestrations.colName', undefined, 'Name'), dataIndex: 'name' },
                      {
                        title: t('orchestrations.colRevision', undefined, 'Revision'),
                        dataIndex: 'active_revision',
                        render: (rev: number) => <Tag color="blue">r{rev}</Tag>,
                      },
                      {
                        title: t('orchestrations.colStages', undefined, 'Stages'),
                        render: (_, d) => (
                          <Space size={[4, 4]} wrap>
                            {d.stages.map((s) => (
                              <Tag key={s.name} color={s.requires_approval ? 'warning' : 'cyan'}>
                                {s.name}
                                {s.requires_approval ? ` (${t('orchestrations.approvalGateTag', undefined, 'Approval')})` : ''}
                              </Tag>
                            ))}
                          </Space>
                        ),
                      },
                      {
                        title: t('orchestrations.colDigest', undefined, 'Stages SHA'),
                        dataIndex: 'stages_sha256',
                        render: (sha: string) => <code>{sha.slice(0, 12)}</code>,
                      },
                    ]}
                  />
                )}
              </Card>
            ),
          },
        ]}
      />

      <Drawer
        width={720}
        open={Boolean(selectedRun)}
        onClose={() => setSelectedRun(null)}
        title={
          selectedRun
            ? `${t('orchestrations.runDrawerTitle', undefined, 'Run Details')} — ${selectedRun.external_ticket_id || selectedRun.run_id}`
            : ''
        }
        extra={
          selectedRun && (
            <Space>
              {permissions.canManage && selectedRun.status === 'WAITING_APPROVAL' && (
                <Button type="primary" size="small" icon={<CheckOutlined />} onClick={() => void handleApprove(selectedRun)}>
                  {t('orchestrations.approve', undefined, 'Approve')}
                </Button>
              )}
              {permissions.canOperate && !TERMINAL_STATUSES.has(selectedRun.status) && (
                <Button danger size="small" icon={<CloseOutlined />} onClick={() => void handleCancel(selectedRun)}>
                  {t('orchestrations.cancel', undefined, 'Cancel')}
                </Button>
              )}
            </Space>
          )
        }
      >
        {selectedRun && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            <Steps size="small" items={buildStageSteps(selectedRun)} />
            {selectedRun.escalation_reason && (
              <Alert
                type="error"
                showIcon
                title={`${t('orchestrations.escalationReason', undefined, 'Escalation reason')}: ${selectedRun.escalation_reason}`}
              />
            )}
            <Typography.Title level={5} style={{ margin: 0 }}>
              {t('orchestrations.stageLinks', undefined, 'Stage Workflow Links')}
            </Typography.Title>
            {selectedRun.stage_links.length === 0 ? (
              <Empty description={t('orchestrations.noStageLinks', undefined, 'No stage links recorded yet')} />
            ) : (
              <Table<OrchestrationStageLink>
                rowKey="link_id"
                size="small"
                dataSource={selectedRun.stage_links}
                pagination={false}
                columns={[
                  { title: t('orchestrations.colStage', undefined, 'Stage'), dataIndex: 'stage_name' },
                  { title: t('orchestrations.colStatus', undefined, 'Status'), dataIndex: 'status', render: (s: string) => <Tag>{s}</Tag> },
                  { title: t('orchestrations.workflowId', undefined, 'Workflow'), dataIndex: 'workflow_id', render: (w: string | null) => (w ? <code>{w}</code> : '-') },
                  { title: t('orchestrations.executionId', undefined, 'Execution'), dataIndex: 'workflow_execution_id', render: (e: string | null) => (e ? <code>{e.slice(0, 14)}</code> : '-') },
                  { title: t('orchestrations.artifactSha', undefined, 'Artifact SHA'), dataIndex: 'artifact_manifest_sha256', render: (h: string | null) => (h ? <code>{h.slice(0, 12)}</code> : '-') },
                ]}
              />
            )}
          </div>
        )}
      </Drawer>
    </div>
  );
};

export default OrchestrationsPage;

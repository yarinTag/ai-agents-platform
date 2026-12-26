import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, Descriptions, Input, Modal, Space, Table, Tag, Typography, message } from 'antd';
import { CopyOutlined, LockOutlined, ReloadOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import {
  getWorkflowResourceLocks,
  prepareWorkflowInterruptionProposal,
  reconcileWorkflowInterruption,
  retireCleanWorkflowResourceLock,
  type InterruptionProposalResponse,
  type WorkflowResourceLockDiagnostic,
} from '../../services/workflowsApi';
import { useResourceLocksText } from '../../i18n/resourceLocks';

const { TextArea } = Input;

interface Props {
  departmentId?: string | null;
  canManage: boolean;
}

const STATE_COLORS: Record<string, string> = {
  pre_dispatch: 'blue',
  pre_dispatch_expired: 'orange',
  paused_clean: 'cyan',
  terminal_ready_to_retire: 'lime',
  terminal_awaiting_cleanup: 'gold',
  active_interruption_candidate: 'red',
  active: 'green',
};

function isCanceledError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const record = err as { name?: unknown; code?: unknown };
  return record.name === 'CanceledError' || record.code === 'ERR_CANCELED';
}

function extractDetail(err: unknown, fallback: string): string {
  if (!err || typeof err !== 'object') return fallback;
  const response = (err as { response?: { data?: { detail?: unknown } } }).response;
  const detail = response?.data?.detail;
  return typeof detail === 'string' && detail.trim() ? detail : fallback;
}

function formatMicros(micros: number): string {
  return `$${(micros / 1_000_000).toFixed(4)}`;
}

export const ResourceLocksPanel: React.FC<Props> = ({ departmentId, canManage }) => {
  const text = useResourceLocksText();
  const [locks, setLocks] = useState<WorkflowResourceLockDiagnostic[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const [target, setTarget] = useState<WorkflowResourceLockDiagnostic | null>(null);
  const [installation, setInstallation] = useState('');
  const [proposal, setProposal] = useState<InterruptionProposalResponse | null>(null);
  const [receiptText, setReceiptText] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const loadControllerRef = useRef<AbortController | null>(null);
  const requestSeqRef = useRef(0);
  const activeTargetIdRef = useRef<string | null>(null);

  const load = useCallback(async () => {
    loadControllerRef.current?.abort();
    const controller = new AbortController();
    loadControllerRef.current = controller;
    const seq = ++requestSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const res = await getWorkflowResourceLocks(departmentId, controller.signal);
      if (seq !== requestSeqRef.current) return;
      setLocks(res.data?.locks || []);
      setTruncated(Boolean(res.data?.truncated));
    } catch (err: unknown) {
      if (isCanceledError(err) || seq !== requestSeqRef.current) return;
      setError(extractDetail(err, text.loadError));
    } finally {
      if (seq === requestSeqRef.current) {
        setLoading(false);
      }
    }
  }, [departmentId, text.loadError]);

  useEffect(() => {
    void load();
    return () => {
      loadControllerRef.current?.abort();
    };
  }, [load]);

  const closeModal = () => {
    if (submitting) return;
    activeTargetIdRef.current = null;
    setTarget(null);
    setInstallation('');
    setProposal(null);
    setReceiptText('');
  };

  const handleRetireClean = async (executionId: string) => {
    setBusyId(executionId);
    try {
      await retireCleanWorkflowResourceLock(executionId);
      message.success(text.retiredOk);
      await load();
    } catch (err: unknown) {
      message.error(extractDetail(err, text.retireFailed));
    } finally {
      setBusyId(null);
    }
  };

  const openReconcile = (row: WorkflowResourceLockDiagnostic) => {
    activeTargetIdRef.current = row.execution_id;
    setTarget(row);
    setInstallation('');
    setProposal(null);
    setReceiptText('');
  };

  const handleGenerateProposal = async () => {
    if (!target || !installation.trim()) return;
    const targetId = target.execution_id;
    setSubmitting(true);
    try {
      const res = await prepareWorkflowInterruptionProposal(targetId, installation.trim());
      if (activeTargetIdRef.current !== targetId) return;
      setProposal(res.data);
    } catch (err: unknown) {
      if (activeTargetIdRef.current === targetId) {
        message.error(extractDetail(err, text.proposalError));
      }
    } finally {
      if (activeTargetIdRef.current === targetId) {
        setSubmitting(false);
      }
    }
  };

  const handleCopyProposal = async () => {
    if (!proposal) return;
    if (!navigator.clipboard?.writeText) {
      message.warning(text.copyFailed);
      return;
    }
    try {
      await navigator.clipboard.writeText(proposal.proposal_json);
      message.success(text.copied);
    } catch {
      message.warning(text.copyFailed);
    }
  };

  const handleSubmitReceipt = async () => {
    if (!target || !proposal) return;
    const targetId = target.execution_id;
    let parsed: Record<string, unknown>;
    try {
      const value: unknown = JSON.parse(receiptText);
      if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('invalid');
      parsed = value as Record<string, unknown>;
    } catch {
      message.error(text.invalidJson);
      return;
    }
    setSubmitting(true);
    try {
      await reconcileWorkflowInterruption(targetId, proposal.proposal_json, parsed);
      if (activeTargetIdRef.current !== targetId) return;
      message.success(text.reconciledOk);
      activeTargetIdRef.current = null;
      setSubmitting(false);
      setTarget(null);
      setInstallation('');
      setProposal(null);
      setReceiptText('');
      await load();
    } catch (err: unknown) {
      if (activeTargetIdRef.current === targetId) {
        message.error(extractDetail(err, text.reconcileFailed));
      }
    } finally {
      if (activeTargetIdRef.current === targetId) {
        setSubmitting(false);
      }
    }
  };

  const renderExpanded = (row: WorkflowResourceLockDiagnostic) => {
    const b = row.blockers;
    const webhooks = row.queued_webhooks || [];
    return (
      <Descriptions size="small" column={1} bordered>
        <Descriptions.Item label={text.queuedWebhooksTitle}>
          {webhooks.length === 0 ? text.none : (
            <Space wrap size={[4, 4]}>
              {webhooks.map(w => (
                <Tag key={w.execution_id} dir="ltr">{w.execution_id} (rev {w.workflow_revision})</Tag>
              ))}
            </Space>
          )}
        </Descriptions.Item>
        {(b?.active_steps?.length ?? 0) > 0 && (
          <Descriptions.Item label={text.activeSteps}>
            <Space wrap size={[4, 4]}>
              {b.active_steps.map(s => <Tag key={s.id} dir="ltr">{s.step_key}: {s.status}</Tag>)}
            </Space>
          </Descriptions.Item>
        )}
        {(b?.unconfirmed_tasks?.length ?? 0) > 0 && (
          <Descriptions.Item label={text.unconfirmedTasks}>
            <Space wrap size={[4, 4]}>
              {b.unconfirmed_tasks.map(t => <Tag key={t.run_id} color="volcano" dir="ltr">{t.run_id} ({t.status})</Tag>)}
            </Space>
          </Descriptions.Item>
        )}
        {(b?.unreleased_workspaces?.length ?? 0) > 0 && (
          <Descriptions.Item label={text.unreleasedWorkspaces}>
            <Space wrap size={[4, 4]}>
              {b.unreleased_workspaces.map(w => <Tag key={w.task_id} color="volcano" dir="ltr">{w.task_id}: {w.state}</Tag>)}
            </Space>
          </Descriptions.Item>
        )}
        {(b?.active_tool_calls?.length ?? 0) > 0 && (
          <Descriptions.Item label={text.activeToolCalls}>
            <Space wrap size={[4, 4]}>
              {b.active_tool_calls.map(c => <Tag key={c.id} dir="ltr">{c.tool_id} ({c.status})</Tag>)}
            </Space>
          </Descriptions.Item>
        )}
        {(b?.open_approvals?.length ?? 0) > 0 && (
          <Descriptions.Item label={text.openApprovals}>
            <Space wrap size={[4, 4]}>
              {b.open_approvals.map(a => <Tag key={a.id} dir="ltr">{a.id} ({a.status})</Tag>)}
            </Space>
          </Descriptions.Item>
        )}
        {(b?.open_sessions?.length ?? 0) > 0 && (
          <Descriptions.Item label={text.openSessions}>
            <Space wrap size={[4, 4]}>
              {b.open_sessions.map(s => <Tag key={s.id} dir="ltr">{s.id} ({s.state})</Tag>)}
            </Space>
          </Descriptions.Item>
        )}
        {(b?.unknown_billing_reservations?.length ?? 0) > 0 && (
          <Descriptions.Item label={text.unknownBilling}>
            <Space wrap size={[4, 4]}>
              {b.unknown_billing_reservations.map(r => (
                <Tag key={r.id} color="purple" dir="ltr">
                  {r.id} ({r.model} · {r.state} · {formatMicros(r.reserved_micros)})
                </Tag>
              ))}
            </Space>
          </Descriptions.Item>
        )}
      </Descriptions>
    );
  };

  const columns = [
    {
      title: text.resource,
      dataIndex: 'resource_key',
      key: 'resource_key',
      render: (key: string) => (
        <Space size={6}>
          <LockOutlined style={{ color: '#f59e0b' }} />
          <Typography.Text code dir="ltr">{key}</Typography.Text>
        </Space>
      ),
    },
    {
      title: text.execution,
      key: 'execution',
      render: (_: unknown, row: WorkflowResourceLockDiagnostic) => (
        <div>
          <div style={{ fontWeight: 600 }}>{row.workflow_name || row.workflow_id || row.execution_id}</div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }} dir="ltr">{row.execution_id}</Typography.Text>
        </div>
      ),
    },
    {
      title: text.state,
      dataIndex: 'ownership_state',
      key: 'ownership_state',
      render: (state: string) => (
        <Tag color={STATE_COLORS[state] || 'default'}>{text.states[state] || state}</Tag>
      ),
    },
    {
      title: text.queued,
      dataIndex: 'queued_webhook_count',
      key: 'queued_webhook_count',
    },
    {
      title: text.evidence,
      dataIndex: 'missing_evidence',
      key: 'missing_evidence',
      render: (items: string[]) =>
        items.length === 0 ? (
          <Typography.Text type="secondary">{text.none}</Typography.Text>
        ) : (
          <Space wrap size={[4, 4]}>
            {items.map(item => (
              <Tag key={item} color={item === 'unknown_billing_reservation_preserved' ? 'purple' : 'volcano'}>
                {text.evidenceLabels[item] || item}
              </Tag>
            ))}
          </Space>
        ),
    },
    ...(canManage ? [{
      title: text.actions,
      key: 'actions',
      render: (_: unknown, row: WorkflowResourceLockDiagnostic) => (
        <Space size={8}>
          {row.can_retire_clean_terminal && (
            <Button
              size="small"
              type="primary"
              loading={busyId === row.execution_id}
              onClick={() => handleRetireClean(row.execution_id)}
            >
              {text.retireClean}
            </Button>
          )}
          {row.can_prepare_recovery && (
            <Button
              size="small"
              icon={<SafetyCertificateOutlined />}
              onClick={() => openReconcile(row)}
            >
              {text.reconcile}
            </Button>
          )}
        </Space>
      ),
    }] : []),
  ];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
        <Button icon={<ReloadOutlined />} onClick={() => void load()} loading={loading}>
          {text.refresh}
        </Button>
      </div>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      {truncated && <Alert type="warning" showIcon message={text.truncatedWarning} style={{ marginBottom: 12 }} />}
      <Table
        dataSource={locks}
        columns={columns}
        rowKey="execution_id"
        loading={loading}
        expandable={{ expandedRowRender: renderExpanded }}
        locale={{ emptyText: text.empty }}
        pagination={{ pageSize: 10 }}
        scroll={{ x: 'max-content' }}
      />
      <Modal
        title={text.modalTitle}
        open={Boolean(target)}
        onCancel={closeModal}
        closable={!submitting}
        maskClosable={!submitting}
        footer={null}
        width={640}
      >
        {target && (
          <Space direction="vertical" style={{ width: '100%' }} size={12}>
            <div>
              <Typography.Text strong dir="ltr">{target.resource_key}</Typography.Text>{' '}
              <Typography.Text type="secondary" dir="ltr">({target.execution_id})</Typography.Text>
            </div>
            <div>
              <label htmlFor="rl-installation" style={{ display: 'block', marginBottom: 4 }}>
                {text.installationLabel}
              </label>
              <Space.Compact style={{ width: '100%' }}>
                <Input
                  id="rl-installation"
                  dir="ltr"
                  value={installation}
                  onChange={e => {
                    setInstallation(e.target.value);
                    if (proposal) setProposal(null);
                  }}
                  placeholder={text.installationPlaceholder}
                />
                <Button
                  type="primary"
                  loading={submitting}
                  disabled={!installation.trim()}
                  onClick={() => void handleGenerateProposal()}
                >
                  {text.generateProposal}
                </Button>
              </Space.Compact>
            </div>
            {proposal && (
              <>
                <Alert type="info" showIcon message={text.proposalReady} />
                <TextArea rows={4} readOnly dir="ltr" value={proposal.proposal_json} />
                <Button icon={<CopyOutlined />} onClick={() => void handleCopyProposal()}>
                  {text.copyProposal}
                </Button>
                <div>
                  <label htmlFor="rl-receipt" style={{ display: 'block', marginBottom: 4 }}>
                    {text.receiptLabel}
                  </label>
                  <TextArea
                    id="rl-receipt"
                    dir="ltr"
                    rows={5}
                    value={receiptText}
                    onChange={e => setReceiptText(e.target.value)}
                    placeholder={text.receiptPlaceholder}
                  />
                </div>
                <Button
                  type="primary"
                  danger
                  loading={submitting}
                  disabled={!receiptText.trim()}
                  onClick={() => void handleSubmitReceipt()}
                >
                  {text.submitReceipt}
                </Button>
              </>
            )}
          </Space>
        )}
      </Modal>
    </div>
  );
};

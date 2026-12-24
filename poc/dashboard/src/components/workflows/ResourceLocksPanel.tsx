import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Button, Input, Modal, Space, Table, Tag, Typography, message } from 'antd';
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
  terminal_awaiting_cleanup: 'gold',
  active_interruption_candidate: 'red',
  active: 'green',
};

export const ResourceLocksPanel: React.FC<Props> = ({ departmentId, canManage }) => {
  const text = useResourceLocksText();
  const [locks, setLocks] = useState<WorkflowResourceLockDiagnostic[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const [target, setTarget] = useState<WorkflowResourceLockDiagnostic | null>(null);
  const [installation, setInstallation] = useState('');
  const [proposal, setProposal] = useState<InterruptionProposalResponse | null>(null);
  const [receiptText, setReceiptText] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const res = await getWorkflowResourceLocks(departmentId, signal);
      setLocks(res.data?.locks || []);
    } catch (err: any) {
      if (err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED') return;
      setError(text.loadError);
    } finally {
      setLoading(false);
    }
  }, [departmentId, text.loadError]);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const handleRetireClean = async (executionId: string) => {
    setBusyId(executionId);
    try {
      await retireCleanWorkflowResourceLock(executionId);
      message.success(text.retiredOk);
      await load();
    } catch {
      message.error(text.retireFailed);
    } finally {
      setBusyId(null);
    }
  };

  const openReconcile = (row: WorkflowResourceLockDiagnostic) => {
    setTarget(row);
    setInstallation('');
    setProposal(null);
    setReceiptText('');
  };

  const handleGenerateProposal = async () => {
    if (!target || !installation.trim()) return;
    setSubmitting(true);
    try {
      const res = await prepareWorkflowInterruptionProposal(target.execution_id, installation.trim());
      setProposal(res.data);
    } catch {
      message.error(text.proposalError);
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmitReceipt = async () => {
    if (!target || !proposal) return;
    let parsed: Record<string, unknown>;
    try {
      const value = JSON.parse(receiptText);
      if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('invalid');
      parsed = value as Record<string, unknown>;
    } catch {
      message.error(text.invalidJson);
      return;
    }
    setSubmitting(true);
    try {
      await reconcileWorkflowInterruption(target.execution_id, proposal.proposal_json, parsed);
      message.success(text.reconciledOk);
      setTarget(null);
      await load();
    } catch {
      message.error(text.reconcileFailed);
    } finally {
      setSubmitting(false);
    }
  };

  const columns = [
    {
      title: text.resource,
      dataIndex: 'resource_key',
      key: 'resource_key',
      render: (key: string) => (
        <Space size={6}>
          <LockOutlined style={{ color: '#f59e0b' }} />
          <Typography.Text code>{key}</Typography.Text>
        </Space>
      ),
    },
    {
      title: text.execution,
      key: 'execution',
      render: (_: unknown, row: WorkflowResourceLockDiagnostic) => (
        <div>
          <div style={{ fontWeight: 600 }}>{row.workflow_name || row.workflow_id || row.execution_id}</div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>{row.execution_id}</Typography.Text>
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
                {item}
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
        <Button icon={<ReloadOutlined />} onClick={() => load()} loading={loading}>
          {text.refresh}
        </Button>
      </div>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Table
        dataSource={locks}
        columns={columns}
        rowKey="execution_id"
        loading={loading}
        locale={{ emptyText: text.empty }}
        pagination={{ pageSize: 10 }}
        scroll={{ x: 'max-content' }}
      />
      <Modal
        title={text.modalTitle}
        open={Boolean(target)}
        onCancel={() => setTarget(null)}
        footer={null}
        width={640}
      >
        {target && (
          <Space direction="vertical" style={{ width: '100%' }} size={12}>
            <div>
              <Typography.Text strong>{target.resource_key}</Typography.Text>{' '}
              <Typography.Text type="secondary">({target.execution_id})</Typography.Text>
            </div>
            <div>
              <div style={{ marginBottom: 4 }}>{text.installationLabel}</div>
              <Space.Compact style={{ width: '100%' }}>
                <Input
                  value={installation}
                  onChange={e => setInstallation(e.target.value)}
                  placeholder={text.installationPlaceholder}
                />
                <Button
                  type="primary"
                  loading={submitting}
                  disabled={!installation.trim()}
                  onClick={handleGenerateProposal}
                >
                  {text.generateProposal}
                </Button>
              </Space.Compact>
            </div>
            {proposal && (
              <>
                <Alert type="info" showIcon message={text.proposalReady} />
                <TextArea rows={4} readOnly value={proposal.proposal_json} />
                <Button
                  icon={<CopyOutlined />}
                  onClick={() => {
                    navigator.clipboard?.writeText(proposal.proposal_json);
                    message.success(text.copied);
                  }}
                >
                  {text.copyProposal}
                </Button>
                <div>
                  <div style={{ marginBottom: 4 }}>{text.receiptLabel}</div>
                  <TextArea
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
                  onClick={handleSubmitReceipt}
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

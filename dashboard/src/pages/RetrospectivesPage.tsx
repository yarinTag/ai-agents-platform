import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Drawer,
  Empty,
  Input,
  Segmented,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  CheckOutlined,
  CloseOutlined,
  EyeOutlined,
  ExperimentOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import { useAuth } from '../context/AuthContext';
import { usePermissions } from '../hooks/usePermissions';
import { useTranslation } from '../i18n';
import {
  RetrospectiveProposal,
  RetrospectiveStatus,
  retrospectivesApi,
} from '../services/retrospectivesApi';

type StatusFilter = 'ALL' | 'PROPOSED' | 'APPROVED' | 'REJECTED';

const STATUS_COLORS: Record<RetrospectiveStatus, string> = {
  PROPOSED: 'processing',
  APPROVED: 'success',
  REJECTED: 'error',
  EXPIRED: 'default',
};

const RetrospectivesPage: React.FC = () => {
  const { t } = useTranslation();
  const { activeDepartmentId, user } = useAuth();
  const permissions = usePermissions();

  const [statusFilter, setStatusFilter] = useState<StatusFilter>('PROPOSED');
  const [proposals, setProposals] = useState<RetrospectiveProposal[]>([]);
  const [selected, setSelected] = useState<RetrospectiveProposal | null>(null);
  const [reviewNote, setReviewNote] = useState('');
  const [loading, setLoading] = useState(false);
  const [actingId, setActingId] = useState<string | null>(null);

  const loadProposals = useCallback(async () => {
    if (!activeDepartmentId) return;
    setLoading(true);
    try {
      const statusParam = statusFilter === 'ALL' ? undefined : statusFilter;
      const list = await retrospectivesApi.listProposals(activeDepartmentId, statusParam);
      setProposals(list);
    } catch {
      setProposals([]);
    } finally {
      setLoading(false);
    }
  }, [activeDepartmentId, statusFilter]);

  useEffect(() => {
    setSelected(null);
    setReviewNote('');
    void loadProposals();
  }, [activeDepartmentId, user?.id, loadProposals]);

  const handleApprove = async (proposal: RetrospectiveProposal, note?: string) => {
    if (!activeDepartmentId) return;
    setActingId(proposal.proposal_id);
    try {
      const updated = await retrospectivesApi.approveProposal(
        activeDepartmentId,
        proposal.proposal_id,
        note?.trim() || undefined
      );
      message.success(t('retrospectives.approvedSuccess', undefined, 'Proposal approved'));
      setSelected((prev) => (prev?.proposal_id === proposal.proposal_id ? updated : prev));
      setReviewNote('');
      void loadProposals();
    } catch {
      message.error(t('retrospectives.actionFailed', undefined, 'Proposal action failed'));
    } finally {
      setActingId(null);
    }
  };

  const handleReject = async (proposal: RetrospectiveProposal, note?: string) => {
    if (!activeDepartmentId) return;
    setActingId(proposal.proposal_id);
    try {
      const updated = await retrospectivesApi.rejectProposal(
        activeDepartmentId,
        proposal.proposal_id,
        note?.trim() || undefined
      );
      message.success(t('retrospectives.rejectedSuccess', undefined, 'Proposal rejected'));
      setSelected((prev) => (prev?.proposal_id === proposal.proposal_id ? updated : prev));
      setReviewNote('');
      void loadProposals();
    } catch {
      message.error(t('retrospectives.actionFailed', undefined, 'Proposal action failed'));
    } finally {
      setActingId(null);
    }
  };

  if (!activeDepartmentId) {
    return (
      <Alert
        type="info"
        showIcon
        message={t(
          'retrospectives.selectDepartment',
          undefined,
          'Select a department to view retrospective proposals.'
        )}
      />
    );
  }

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 12,
        }}
      >
        <Space>
          <ExperimentOutlined style={{ fontSize: 22, color: '#38bdf8' }} />
          <div>
            <Typography.Title level={4} style={{ margin: 0 }}>
              {t('retrospectives.title', undefined, 'Automated Retrospectives')}
            </Typography.Title>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {t(
                'retrospectives.subtitle',
                undefined,
                'Governed skill & memory proposals extracted from reverts, reviews, and execution failures'
              )}
            </Typography.Text>
          </div>
        </Space>
        <Space wrap>
          <Segmented
            value={statusFilter}
            onChange={(val) => setStatusFilter(val as StatusFilter)}
            options={[
              { label: t('retrospectives.filterAll', undefined, 'All'), value: 'ALL' },
              { label: t('retrospectives.statusProposed', undefined, 'Proposed'), value: 'PROPOSED' },
              { label: t('retrospectives.statusApproved', undefined, 'Approved'), value: 'APPROVED' },
              { label: t('retrospectives.statusRejected', undefined, 'Rejected'), value: 'REJECTED' },
            ]}
          />
          <Button icon={<ReloadOutlined />} onClick={() => void loadProposals()} loading={loading}>
            {t('retrospectives.refresh', undefined, 'Refresh')}
          </Button>
        </Space>
      </div>

      <Card size="small">
        {proposals.length === 0 && !loading ? (
          <Empty
            description={t(
              'retrospectives.noProposals',
              undefined,
              'No retrospective proposals found for this filter'
            )}
          />
        ) : (
          <Table<RetrospectiveProposal>
            rowKey="proposal_id"
            size="small"
            loading={loading}
            dataSource={proposals}
            pagination={{ pageSize: 20 }}
            columns={[
              {
                title: t('retrospectives.colSource', undefined, 'Source'),
                key: 'source',
                render: (_, p) => (
                  <Space size={6}>
                    <Tag color="cyan">{p.source_kind}</Tag>
                    <code>{p.source_id}</code>
                  </Space>
                ),
              },
              {
                title: t('retrospectives.colTarget', undefined, 'Target'),
                key: 'target',
                render: (_, p) => (
                  <Space size={6}>
                    <Tag color={p.target_kind === 'MEMORY' ? 'purple' : 'geekblue'}>{p.target_kind}</Tag>
                    {p.target_ref ? <code>{p.target_ref}</code> : <span>—</span>}
                  </Space>
                ),
              },
              {
                title: t('retrospectives.colStatus', undefined, 'Status'),
                dataIndex: 'status',
                render: (st: RetrospectiveStatus) => <Tag color={STATUS_COLORS[st] || 'default'}>{st}</Tag>,
              },
              {
                title: t('retrospectives.colCreatedBy', undefined, 'Author'),
                dataIndex: 'created_by',
                render: (c: string) => <code>{c}</code>,
              },
              {
                title: t('retrospectives.colCreatedAt', undefined, 'Created'),
                dataIndex: 'created_at',
                render: (ts: string) => <Typography.Text type="secondary">{ts.slice(0, 19)}</Typography.Text>,
              },
              {
                title: t('retrospectives.colActions', undefined, 'Actions'),
                key: 'actions',
                render: (_, p) => (
                  <Space size="small">
                    <Button
                      size="small"
                      icon={<EyeOutlined />}
                      onClick={() => {
                        setSelected(p);
                        setReviewNote('');
                      }}
                    >
                      {t('retrospectives.inspect', undefined, 'Inspect')}
                    </Button>
                    {permissions.canManage && p.status === 'PROPOSED' && (
                      <>
                        <Button
                          size="small"
                          type="primary"
                          icon={<CheckOutlined />}
                          loading={actingId === p.proposal_id}
                          onClick={() => void handleApprove(p)}
                        >
                          {t('retrospectives.approve', undefined, 'Approve')}
                        </Button>
                        <Button
                          size="small"
                          danger
                          icon={<CloseOutlined />}
                          loading={actingId === p.proposal_id}
                          onClick={() => void handleReject(p)}
                        >
                          {t('retrospectives.reject', undefined, 'Reject')}
                        </Button>
                      </>
                    )}
                  </Space>
                ),
              },
            ]}
          />
        )}
      </Card>

      <Drawer
        width={680}
        open={Boolean(selected)}
        onClose={() => setSelected(null)}
        title={
          selected
            ? `${t('retrospectives.drawerTitle', undefined, 'Proposal Review')} — ${selected.proposal_id}`
            : ''
        }
      >
        {selected && (
          <Space direction="vertical" size="middle" style={{ width: '100%' }}>
            <Descriptions size="small" column={2} bordered>
              <Descriptions.Item label={t('retrospectives.colStatus', undefined, 'Status')}>
                <Tag color={STATUS_COLORS[selected.status] || 'default'}>{selected.status}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label={t('retrospectives.colTarget', undefined, 'Target')}>
                <Tag color="purple">{selected.target_kind}</Tag>{' '}
                {selected.target_ref && <code>{selected.target_ref}</code>}
              </Descriptions.Item>
              <Descriptions.Item label={t('retrospectives.colSource', undefined, 'Source')}>
                {selected.source_kind}: <code>{selected.source_id}</code>
              </Descriptions.Item>
              <Descriptions.Item label={t('retrospectives.evidenceHash', undefined, 'Evidence SHA')}>
                <code>{selected.evidence_sha256.slice(0, 16)}</code>
              </Descriptions.Item>
              {selected.reviewed_by && (
                <Descriptions.Item label={t('retrospectives.reviewedBy', undefined, 'Reviewed By')}>
                  <code>{selected.reviewed_by}</code>
                </Descriptions.Item>
              )}
              {selected.promoted_memory_id && (
                <Descriptions.Item label={t('retrospectives.promotedMemory', undefined, 'Memory ID')}>
                  <code>{selected.promoted_memory_id}</code>
                </Descriptions.Item>
              )}
            </Descriptions>

            <div>
              <Typography.Text strong>
                {t('retrospectives.evidenceSummary', undefined, 'Redacted Evidence Summary')}
              </Typography.Text>
              <pre
                style={{
                  marginTop: 6,
                  padding: 12,
                  borderRadius: 6,
                  background: '#0f172a',
                  border: '1px solid #1e293b',
                  overflowX: 'auto',
                  fontSize: 12,
                }}
              >
                {JSON.stringify(selected.evidence_summary, null, 2)}
              </pre>
            </div>

            <div>
              <Typography.Text strong>
                {t('retrospectives.proposedDiff', undefined, 'Proposed Diff')}
              </Typography.Text>
              <pre
                style={{
                  marginTop: 6,
                  padding: 12,
                  borderRadius: 6,
                  background: '#0f172a',
                  border: '1px solid #1e293b',
                  overflowX: 'auto',
                  fontSize: 12,
                }}
              >
                {JSON.stringify(selected.proposed_diff, null, 2)}
              </pre>
            </div>

            {selected.review_note && (
              <Alert
                type="info"
                showIcon
                message={t('retrospectives.reviewNoteLabel', undefined, 'Review Note')}
                description={selected.review_note}
              />
            )}

            {permissions.canManage && selected.status === 'PROPOSED' && (
              <Card size="small">
                <Space direction="vertical" size="small" style={{ width: '100%' }}>
                  <Input.TextArea
                    rows={2}
                    maxLength={500}
                    value={reviewNote}
                    onChange={(e) => setReviewNote(e.target.value)}
                    placeholder={t('retrospectives.reviewNotePlaceholder', undefined, 'Optional review note...')}
                  />
                  <Space>
                    <Button
                      type="primary"
                      icon={<CheckOutlined />}
                      loading={actingId === selected.proposal_id}
                      onClick={() => void handleApprove(selected, reviewNote)}
                    >
                      {t('retrospectives.approve', undefined, 'Approve')}
                    </Button>
                    <Button
                      danger
                      icon={<CloseOutlined />}
                      loading={actingId === selected.proposal_id}
                      onClick={() => void handleReject(selected, reviewNote)}
                    >
                      {t('retrospectives.reject', undefined, 'Reject')}
                    </Button>
                  </Space>
                </Space>
              </Card>
            )}
          </Space>
        )}
      </Drawer>
    </Space>
  );
};

export default RetrospectivesPage;

import React, { useEffect, useState } from 'react';
import { Drawer, Table, Tag, Button, Space, Empty, message } from 'antd';
import { CheckCircleOutlined, StopOutlined, WarningOutlined } from '@ant-design/icons';
import { api } from '../services/httpClient';
import { useTranslation } from '../i18n';

export interface McpToolApproval {
  connector_id: string;
  tool_name: string;
  approved_schema_sha256: string | null;
  latest_observed_sha256: string;
  status: 'PENDING_APPROVAL' | 'APPROVED' | 'DRIFT_BLOCKED' | 'REVOKED';
  approved_by: string | null;
  approved_at: string | null;
  revoked_reason: string | null;
}

interface Props {
  connectorId: string | null;
  connectorName?: string;
  open: boolean;
  onClose: () => void;
}

const STATUS_COLORS: Record<string, string> = {
  APPROVED: 'success',
  PENDING_APPROVAL: 'processing',
  DRIFT_BLOCKED: 'warning',
  REVOKED: 'error',
};

export const McpToolApprovalsDrawer: React.FC<Props> = ({ connectorId, connectorName, open, onClose }) => {
  const { t } = useTranslation();
  const [rows, setRows] = useState<McpToolApproval[]>([]);
  const [loading, setLoading] = useState(false);

  const load = async () => {
    if (!connectorId) return;
    setLoading(true);
    try {
      const res = await api.get<McpToolApproval[]>(`/api/v1/mcp/connectors/${encodeURIComponent(connectorId)}/tool-approvals`);
      setRows(res.data);
    } catch {
      setRows([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open && connectorId) void load();
  }, [open, connectorId]);

  const handleApprove = async (item: McpToolApproval) => {
    if (!connectorId) return;
    try {
      await api.post(
        `/api/v1/mcp/connectors/${encodeURIComponent(connectorId)}/tool-approvals/${encodeURIComponent(item.tool_name)}/approve`,
        { expected_sha256: item.latest_observed_sha256 }
      );
      message.success(t('mcpGovernance.approvedSuccess', undefined, 'Tool schema approved'));
      void load();
    } catch {
      message.error(t('mcpGovernance.actionFailed', undefined, 'Action failed'));
    }
  };

  const handleRevoke = async (item: McpToolApproval) => {
    if (!connectorId) return;
    try {
      await api.post(
        `/api/v1/mcp/connectors/${encodeURIComponent(connectorId)}/tool-approvals/${encodeURIComponent(item.tool_name)}/revoke`,
        { reason: 'Revoked by administrator' }
      );
      message.success(t('mcpGovernance.revokedSuccess', undefined, 'Tool approval revoked'));
      void load();
    } catch {
      message.error(t('mcpGovernance.actionFailed', undefined, 'Action failed'));
    }
  };

  return (
    <Drawer
      width={720}
      open={open}
      onClose={onClose}
      title={`${t('mcpGovernance.title', undefined, 'MCP Tool Schema Governance')}${connectorName ? ` — ${connectorName}` : ''}`}
    >
      {rows.length === 0 && !loading ? (
        <Empty description={t('mcpGovernance.noTools', undefined, 'No discovered remote MCP tool schemas yet')} />
      ) : (
        <Table<McpToolApproval>
          rowKey="tool_name"
          size="small"
          loading={loading}
          dataSource={rows}
          pagination={false}
          columns={[
            { title: t('mcpGovernance.toolName', undefined, 'Tool'), dataIndex: 'tool_name' },
            {
              title: t('mcpGovernance.status', undefined, 'Status'),
              dataIndex: 'status',
              render: (st: string) => (
                <Tag color={STATUS_COLORS[st] || 'default'} icon={st === 'DRIFT_BLOCKED' ? <WarningOutlined /> : undefined}>
                  {st}
                </Tag>
              ),
            },
            {
              title: 'Schema SHA',
              render: (_, r) => <code>{r.latest_observed_sha256.slice(0, 12)}</code>,
            },
            {
              title: t('mcpGovernance.actions', undefined, 'Actions'),
              render: (_, r) => (
                <Space>
                  {r.status !== 'APPROVED' && (
                    <Button size="small" type="primary" icon={<CheckCircleOutlined />} onClick={() => void handleApprove(r)}>
                      {t('mcpGovernance.approve', undefined, 'Approve')}
                    </Button>
                  )}
                  {r.status !== 'REVOKED' && (
                    <Button size="small" danger icon={<StopOutlined />} onClick={() => void handleRevoke(r)}>
                      {t('mcpGovernance.revoke', undefined, 'Revoke')}
                    </Button>
                  )}
                </Space>
              ),
            },
          ]}
        />
      )}
    </Drawer>
  );
};

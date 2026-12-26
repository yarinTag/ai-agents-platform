import type { WorkflowHubText } from '../i18n/workflowHub';
import { Button, Tag, Space } from 'antd';
import { EyeOutlined, CheckCircleOutlined, CloseCircleOutlined, ClockCircleOutlined, SyncOutlined } from '@ant-design/icons';
import { WorkflowExecution } from '../types/mcp';
import { formatCost } from '../services/workflowCosts';
import { WorkflowRunControls } from '../components/workflows/WorkflowRunControls';

import type { useWorkflowsPage } from './useWorkflowsPage';

export const createWorkflowExecutionColumns = (model: Pick<
  ReturnType<typeof useWorkflowsPage>,
  | 'workflows'
  | 'setDetailDrawerOpen'
  | 'setSelectedExecution'
  | 'loadData'
>, text: WorkflowHubText, locale: string, openRunLogs: (workflowId: string, executionId: string) => void) => {
  const {
    workflows,
    setDetailDrawerOpen,
    setSelectedExecution,
    loadData,
  } = model;
  const executionColumns = [
    {
      title: text.executionId,
      dataIndex: 'id',
      key: 'id',
      render: (id: string, record: WorkflowExecution) => (
        <Space direction="vertical" size={2}>
          <span style={{ fontFamily: 'monospace', color: '#58a6ff', fontWeight: 600 }}>
            {id}
          </span>
          {record.is_deduplicated && (
            <Tag color="purple" style={{ fontSize: 10, lineHeight: '14px' }}>
              ⚡ {text.cachedRun}
            </Tag>
          )}
        </Space>
      ),
    },
    {
      title: text.workflow,
      dataIndex: 'workflow_id',
      key: 'workflow_id',
      render: (wfId: string) => {
        const wf = workflows.find((w) => w.id === wfId);
        return (
          <div>
            <strong style={{ color: '#f0f6fc' }}>{wf?.name || wfId}</strong>
            <div style={{ color: '#8b949e', fontSize: 11 }}>{wfId}</div>
          </div>
        );
      },
    },
    {
      title: text.trigger,
      dataIndex: 'trigger_type',
      key: 'trigger_type',
      render: (trigger: string) => {
        let color = 'default';
        if (trigger === 'PLAYGROUND') color = 'magenta';
        if (trigger === 'MANUAL') color = 'blue';
        if (trigger === 'WEBHOOK') color = 'cyan';
        if (trigger === 'CRON') color = 'purple';
        return <Tag color={color}>{trigger}</Tag>;
      },
    },
    {
      title: text.status,
      dataIndex: 'status',
      key: 'status',
      render: (status: string) => {
        if (status === 'COMPLETED') {
          return <Tag icon={<CheckCircleOutlined />} color="success">COMPLETED</Tag>;
        }
        if (status === 'RUNNING') {
          return <Tag icon={<SyncOutlined spin />} color="processing">RUNNING</Tag>;
        }
        if (status === 'QUEUED') {
          return <Tag icon={<ClockCircleOutlined />} color="warning">QUEUED</Tag>;
        }
        if (status === 'FAILED') {
          return <Tag icon={<CloseCircleOutlined />} color="error">FAILED</Tag>;
        }
        return <Tag color="default">{status}</Tag>;
      },
    },
    {
      title: text.tokensCost,
      key: 'tokens',
      render: (_: any, record: WorkflowExecution) => (
        <div>
          <span style={{ color: '#c9d1d9', fontSize: 12 }}>
            {(record.total_input_tokens + record.total_output_tokens).toLocaleString(locale)} {text.tokens}
          </span>
          <div style={{ color: '#58a6ff', fontSize: 11 }}>
            {formatCost(record.cost_summary, record.total_cost_usd, locale)}
          </div>
        </div>
      ),
    },
    {
      title: text.created,
      dataIndex: 'created_at',
      key: 'created_at',
      render: (d: string) => (
        <span style={{ color: '#8b949e', fontSize: 12 }}>
          {d ? new Date(d).toLocaleString(locale) : '-'}
        </span>
      ),
    },
    {
      title: text.actions,
      key: 'actions',
      width: 90,
      render: (_: any, record: WorkflowExecution) => (
        <Space wrap>
          <Button size="small" icon={<EyeOutlined />} onClick={() => {
            setSelectedExecution(record);
            setDetailDrawerOpen(true);
          }}>{text.inspect}</Button>
          <WorkflowRunControls compact execution={record}
            revision={workflows.find(workflow => workflow.id === record.workflow_id)?.revision}
            refresh={() => { void loadData(); }} onRerun={id => openRunLogs(record.workflow_id, id)} />
        </Space>
      ),
    },
  ];

  return executionColumns;
};

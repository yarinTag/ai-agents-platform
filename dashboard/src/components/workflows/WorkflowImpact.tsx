import { useEffect, useState } from 'react';
import { Alert, Button, Select, Space, Table } from 'antd';
import { useTranslation } from '../../i18n';
import { useWorkflowImpactText } from '../../i18n/workflowImpact';
import { getWorkflowImpact, type WorkflowImpactRow, type WorkflowReliability } from '../../services/workflowsApi';

export function WorkflowImpact() {
  const text = useWorkflowImpactText();
  const { locale } = useTranslation();
  const [window, setWindow] = useState<WorkflowReliability['window']>('7d');
  const [rows, setRows] = useState<WorkflowImpactRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setFailed(false);
    setRows([]);
    void getWorkflowImpact(window, controller.signal).then(({ data }) => {
      if (!controller.signal.aborted) setRows(data.workflows);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [window, refresh]);

  const number = new Intl.NumberFormat(locale, { maximumFractionDigits: 2 });
  return (
    <Space direction="vertical" style={{ width: '100%' }}>
      <Space wrap>
        <Select aria-label={text.window} value={window} onChange={setWindow} options={[
          { value: '24h', label: text.day }, { value: '7d', label: text.week }, { value: '30d', label: text.month },
        ]} />
        <Button onClick={() => setRefresh(value => value + 1)}>{text.refresh}</Button>
      </Space>
      {failed && <Alert type="error" message={text.error} showIcon />}
      <Table<WorkflowImpactRow> rowKey="workflow_id" dataSource={rows} loading={loading}
        locale={{ emptyText: text.empty }} scroll={{ x: 'max-content' }} pagination={{ pageSize: 10 }}
        columns={[
          { title: text.workflow, dataIndex: 'name' },
          { title: text.tracked, dataIndex: 'pull_requests' },
          { title: text.merged, dataIndex: 'merged' },
          { title: text.reverted, dataIndex: 'reverted' },
          { title: text.open, dataIndex: 'open' },
          { title: text.closed, dataIndex: 'closed' },
          { title: text.unobserved, dataIndex: 'unobserved' },
          { title: text.comments, render: (_, row) => row.pull_requests_with_observations
            ? number.format(row.review_comments_observed) : '—' },
          { title: text.mergeTime, render: (_, row) => row.average_time_to_merge_seconds === null
            ? '—' : number.format(row.average_time_to_merge_seconds / 3600) },
        ]} />
    </Space>
  );
}

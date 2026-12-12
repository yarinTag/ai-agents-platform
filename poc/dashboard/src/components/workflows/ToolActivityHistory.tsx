import { useEffect, useState } from 'react';
import { Alert, Button, Space } from 'antd';
import { useWorkflowRunText } from '../../i18n/workflowRun';
import { getWorkflowToolActivity, type WorkflowToolActivityPage } from '../../services/workflowsApi';
import { StepEventTimeline } from './StepEventTimeline';

type Cursor = { before?: number; after?: number };

export function ToolActivityHistory({ executionId, stepId }: { executionId: string; stepId: string }) {
  const copy = useWorkflowRunText();
  const [cursor, setCursor] = useState<Cursor | null>(null);
  const [page, setPage] = useState<WorkflowToolActivityPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!cursor) return;
    const request = new AbortController();
    setLoading(true);
    setFailed(false);
    void getWorkflowToolActivity(executionId, stepId, cursor, request.signal)
      .then(({ data }) => {
        if (!request.signal.aborted) setPage(data);
      })
      .catch(() => {
        if (!request.signal.aborted) {
          setFailed(true);
          setPage(null);
        }
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
  }, [cursor, executionId, stepId]);

  const older = page?.before;
  const newer = page?.after;
  return (
    <Space direction="vertical" size={6} style={{ width: '100%' }}>
      <Space wrap size={6}>
        <Button size="small" loading={loading} onClick={() => {
          setCursor(cursor ? null : {});
          setPage(null);
          setFailed(false);
        }}>{cursor ? copy.hideToolHistory : copy.showToolHistory}</Button>
        {older != null && <Button size="small" disabled={loading} onClick={() => setCursor({ before: older })}>
          {copy.olderToolEvents}
        </Button>}
        {newer != null && <Button size="small" disabled={loading} onClick={() => setCursor({ after: newer })}>
          {copy.newerToolEvents}
        </Button>}
        {failed && <Button size="small" onClick={() => setCursor({ ...cursor })}>{copy.refresh}</Button>}
      </Space>
      {failed && <Alert type="error" showIcon message={copy.loadFailed} />}
      {page && <StepEventTimeline key={String(page.events[0]?.seq ?? 'empty')} events={page.events} />}
    </Space>
  );
}

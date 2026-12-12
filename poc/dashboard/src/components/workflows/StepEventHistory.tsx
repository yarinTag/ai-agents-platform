import { useEffect, useState } from 'react';
import { Alert, Button, Space } from 'antd';
import { useWorkflowRunText } from '../../i18n/workflowRun';
import { getWorkflowStepEvents, type WorkflowStepEventPage } from '../../services/workflowsApi';
import { StepEventTimeline } from './StepEventTimeline';

export function StepEventHistory({ executionId, stepId, initialBefore }: {
  executionId: string;
  stepId: string;
  initialBefore: number;
}) {
  const copy = useWorkflowRunText();
  const [positions, setPositions] = useState<number[]>([]);
  const [retry, setRetry] = useState(0);
  const [page, setPage] = useState<WorkflowStepEventPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const before = positions[positions.length - 1];

  useEffect(() => {
    if (before === undefined) return;
    const request = new AbortController();
    setLoading(true);
    void getWorkflowStepEvents(executionId, stepId, before, request.signal)
      .then(({ data }) => {
        if (!request.signal.aborted) setPage(data);
      })
      .catch(() => {
        if (!request.signal.aborted) setFailed(true);
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
  }, [before, retry, executionId, stepId]);

  function navigate(next: number[]) {
    setPage(null);
    setFailed(false);
    setLoading(next.length !== 0);
    setPositions(next);
  }

  const older = page?.before;
  return (
    <Space direction="vertical" size={6} style={{ width: '100%' }}>
      <Space wrap size={6}>
        <Button size="small" onClick={() => navigate(before === undefined ? [initialBefore] : [])}>
          {before === undefined ? copy.showEventHistory : copy.hideEventHistory}
        </Button>
        {older != null && <Button size="small" disabled={loading} onClick={() => navigate([...positions, older])}>
          {copy.olderEvents}
        </Button>}
        {positions.length > 1 && <Button size="small" disabled={loading} onClick={() => navigate(positions.slice(0, -1))}>
          {copy.newerEvents}
        </Button>}
        {failed && <Button size="small" onClick={() => {
          setFailed(false);
          setLoading(true);
          setRetry(attempt => attempt + 1);
        }}>{copy.refresh}</Button>}
      </Space>
      {loading && <span role="status">{copy.loadingEvents}</span>}
      {failed && <Alert type="error" showIcon message={copy.loadFailed} />}
      {page && <StepEventTimeline key={before} events={page.events} />}
    </Space>
  );
}

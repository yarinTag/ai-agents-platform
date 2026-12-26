import { useEffect, useState } from 'react';
import { Alert, Button, Space } from 'antd';
import axios from 'axios';
import { useWorkflowRunText } from '../../i18n/workflowRun';
import { getWorkflowStepEvents, type WorkflowStepEventPage } from '../../services/workflowsApi';
import { StepEventTimeline } from './StepEventTimeline';

export function StepEventHistory({ executionId, stepId, initialBefore, currentAnchor, refreshExecution }: {
  executionId: string;
  stepId: string;
  initialBefore: number;
  currentAnchor: string;
  refreshExecution: () => void;
}) {
  const copy = useWorkflowRunText();
  const [positions, setPositions] = useState<number[]>([]);
  const [anchor, setAnchor] = useState<string>();
  const [retry, setRetry] = useState(0);
  const [page, setPage] = useState<WorkflowStepEventPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<'load' | 'stale'>();
  const [staleAnchor, setStaleAnchor] = useState<string>();
  const before = positions[positions.length - 1];
  const awaitingRefresh = before === undefined && staleAnchor === currentAnchor;

  useEffect(() => {
    if (before === undefined || !anchor) return;
    const request = new AbortController();
    setLoading(true);
    void getWorkflowStepEvents(executionId, stepId, before, anchor, request.signal)
      .then(({ data }) => {
        if (!request.signal.aborted) setPage(data);
      })
      .catch((cause: unknown) => {
        if (request.signal.aborted) return;
        const status = axios.isAxiosError(cause) ? cause.response?.status : undefined;
        setError(status === 409 ? 'stale' : 'load');
        if (status === 409) setStaleAnchor(anchor);
        if (status === 401 || status === 403 || status === 404) refreshExecution();
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
  }, [anchor, before, retry, executionId, stepId, refreshExecution]);

  function navigate(next: number[]) {
    setPage(null);
    setError(undefined);
    setLoading(next.length !== 0);
    setPositions(next);
  }

  const older = page?.before;
  return (
    <Space direction="vertical" size={6} style={{ width: '100%' }}>
      <Space wrap size={6}>
        <Button size="small" disabled={awaitingRefresh} onClick={() => {
          setAnchor(before === undefined ? currentAnchor : undefined);
          navigate(before === undefined ? [initialBefore] : []);
        }}>
          {before === undefined ? copy.showEventHistory : copy.hideEventHistory}
        </Button>
        {older != null && <Button size="small" disabled={loading} onClick={() => navigate([...positions, older])}>
          {copy.olderEvents}
        </Button>}
        {positions.length > 1 && <Button size="small" disabled={loading || error === 'stale'} onClick={() => navigate(positions.slice(0, -1))}>
          {copy.newerEvents}
        </Button>}
        {error === 'load' && <Button size="small" onClick={() => {
          setError(undefined);
          setLoading(true);
          setRetry(attempt => attempt + 1);
        }}>{copy.refresh}</Button>}
      </Space>
      {loading && <span role="status">{copy.loadingEvents}</span>}
      {error === 'load' && <Alert type="error" showIcon message={copy.loadFailed} />}
      {(error === 'stale' || awaitingRefresh) && <Alert type="warning" showIcon message={copy.eventHistoryChanged}
        action={<Button size="small" onClick={() => {
          navigate([]);
          setAnchor(undefined);
          refreshExecution();
        }}>{copy.refresh}</Button>} />}
      {page && <StepEventTimeline key={before} events={page.events} outputScope={{ executionId, stepId }} />}
    </Space>
  );
}

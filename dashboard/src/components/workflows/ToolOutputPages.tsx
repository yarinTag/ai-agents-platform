import { useEffect, useState } from 'react';
import { Button, Space, Typography } from 'antd';
import { useWorkflowRunText } from '../../i18n/workflowRun';
import { getWorkflowToolOutput, type WorkflowToolOutputPage } from '../../services/workflowsApi';

export interface ToolOutputScope {
  executionId: string;
  stepId: string;
}

export function ToolOutputPages({ executionId, stepId, callId }: ToolOutputScope & { callId: string }) {
  const copy = useWorkflowRunText();
  const [request, setRequest] = useState<{ page: number }>();
  const [result, setResult] = useState<{ request: typeof request; data?: WorkflowToolOutputPage }>();

  useEffect(() => {
    if (!request) return;
    const controller = new AbortController();
    void getWorkflowToolOutput(executionId, stepId, callId, request.page, controller.signal)
      .then(({ data }) => {
        if (!controller.signal.aborted) setResult({ request, data });
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult({ request });
      });
    return () => controller.abort();
  }, [executionId, stepId, callId, request]);

  if (!request) return <Button size="small" onClick={() => setRequest({ page: 0 })}>{copy.toolOutputPages}</Button>;
  const loading = result?.request !== request;
  const page = loading ? undefined : result?.data;
  if (!page) return <Space role="status">
    {loading ? <Button size="small" loading>{copy.toolOutputPages}</Button> : <>
      <Typography.Text type="danger">{copy.toolOutputLoadError}</Typography.Text>
      <Button size="small" onClick={() => setRequest({ page: request.page })}>{copy.toolOutputRetry}</Button>
    </>}
  </Space>;
  return <div>
    <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 260, overflow: 'auto' }}>{page.text}</pre>
    <Space wrap>
      <Button size="small" disabled={page.page === 0}
        onClick={() => setRequest({ page: page.page - 1 })}>{copy.toolOutputPrevious}</Button>
      <Typography.Text>{copy.toolOutputPage} {page.page + 1}</Typography.Text>
      <Button size="small" disabled={page.next_page === null} onClick={() => {
        if (page.next_page !== null) setRequest({ page: page.next_page });
      }}>{copy.toolOutputNext}</Button>
    </Space>
    {page.truncated && page.next_page === null && <div>{copy.toolOutputLimit}</div>}
  </div>;
}

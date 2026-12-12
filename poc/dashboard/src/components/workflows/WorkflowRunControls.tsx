import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Popconfirm, Space } from 'antd';
import { useWorkflowRunText } from '../../i18n/workflowRun';
import { cancelWorkflowExecution, rerunWorkflowExecution } from '../../services/workflowsApi';
import type { WorkflowExecution } from '../../types/mcp';

type Action = 'cancel' | 'rerun';

export function WorkflowRunControls({ execution, revision, refresh, onRerun, compact = false }: {
  execution: WorkflowExecution;
  revision: number | undefined;
  refresh: () => void;
  onRerun: (executionId: string) => void;
  compact?: boolean;
}) {
  const copy = useWorkflowRunText();
  const active = execution.status === 'RUNNING' || execution.status === 'WAITING_INPUT';
  const request = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState<Action | null>(null);
  const [failed, setFailed] = useState<Action | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  const submit = async (action: Action) => {
    if (request.current || (action === 'rerun' && revision === undefined)) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(action);
    setFailed(null);
    try {
      if (action === 'rerun' && revision !== undefined) {
        const { data } = await rerunWorkflowExecution(execution.id, revision, controller.signal);
        if (!controller.signal.aborted) onRerun(data.id);
      } else {
        await cancelWorkflowExecution(execution.id, controller.signal);
        if (!controller.signal.aborted) refresh();
      }
    } catch {
      if (!controller.signal.aborted) {
        setFailed(action);
        refresh();
      }
    } finally {
      if (!controller.signal.aborted) setBusy(null);
      request.current = null;
    }
  };

  if (!execution.can_cancel && (!execution.can_rerun || revision === undefined)) return null;
  const size = compact ? 'small' : 'middle';
  return (
    <Space direction="vertical">
      {execution.can_cancel && (
        <Popconfirm title={active ? copy.cancelActivePrompt : copy.cancelQueuedPrompt}
          onConfirm={() => submit('cancel')} okButtonProps={{ danger: true }}>
          <Button size={size} danger loading={busy === 'cancel'}>{active ? copy.cancelActive : copy.cancelQueued}</Button>
        </Popconfirm>
      )}
      {execution.can_rerun && revision !== undefined && (
        <Popconfirm title={copy.rerunPrompt.replace('{revision}', String(revision))}
          description={copy.rerunDescription} onConfirm={() => submit('rerun')}>
          <Button size={size} loading={busy === 'rerun'}>{copy.rerunWorkflow}</Button>
        </Popconfirm>
      )}
      {failed && <Alert type="warning" showIcon message={failed === 'cancel' ? copy.cancelRunFailed : copy.rerunFailed} />}
    </Space>
  );
}

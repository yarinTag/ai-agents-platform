import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { useAuth } from '../context/AuthContext';
import {
  getWorkflow, getWorkflowExecution, getWorkflowExecutions,
} from '../services/workflowsApi';
import { streamWorkflowActivity, WorkflowActivityAccessError } from '../services/workflowActivityStream';
import type { PlatformWorkflow, WorkflowExecution } from '../types/mcp';

type Snapshot = {
  scope: string;
  workflow: PlatformWorkflow;
  runs: WorkflowExecution[];
  execution: WorkflowExecution | null;
};
const isActive = (run: WorkflowExecution) =>
  ['PENDING', 'QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT', 'CANCELLING'].includes(run.status);
const denied = (cause: unknown) => {
  const status = cause instanceof WorkflowActivityAccessError ? cause.status
    : axios.isAxiosError(cause) ? cause.response?.status : undefined;
  return status === 401 || status === 403 || status === 404;
};

export function useWorkflowLogData(workflowId: string | undefined, selectedId: string | null) {
  const { activeDepartmentId, organization, user, token } = useAuth();
  const scope = JSON.stringify([organization?.id, user?.id, activeDepartmentId, workflowId, selectedId]);
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision(value => value + 1), []);

  useEffect(() => {
    if (!workflowId || !token) return;
    const request = new AbortController();
    const { signal } = request;
    let workflow: PlatformWorkflow | undefined;
    let runs: WorkflowExecution[] = [];
    let historyLoadedAt: number | undefined;
    let executionId = selectedId;
    let timer: number | undefined;
    let shouldRefresh = true;
    let watchSelected = false;
    let cursor: string | undefined;
    setLoading(true);
    setError('');

    const load = async () => {
      const refreshHistory = historyLoadedAt === undefined || performance.now() - historyLoadedAt >= 10_000;
      const [metadata, history] = await Promise.all([
        workflow ? Promise.resolve(workflow) : getWorkflow(workflowId, signal).then(({ data }) => data),
        refreshHistory ? getWorkflowExecutions(workflowId, 200, undefined, signal) : undefined,
      ]);
      workflow = metadata;
      if (history) {
        runs = history.data;
        historyLoadedAt = performance.now();
      }
      executionId ??= runs[0]?.id ?? null;
      const execution = executionId ? (await getWorkflowExecution(executionId, signal)).data : null;
      if (execution && execution.workflow_id !== workflowId) throw new Error('Execution does not belong to this workflow');
      if (signal.aborted) return;
      if (execution) runs = runs.map(run => run.id === execution.id ? { ...run, ...execution } : run);
      setSnapshot({ scope, workflow, runs, execution });
      setError('');
      watchSelected = Boolean(execution && isActive(execution));
      shouldRefresh = watchSelected || runs.some(isActive);
      setLoading(false);
    };

    const refreshRun = async () => {
      let delay = 10_000;
      try {
        if (watchSelected && executionId) {
          try {
            await streamWorkflowActivity(executionId, cursor, signal, async activity => {
              await load();
              cursor = activity.cursor;
            });
            // A normal stream rotation reconnects promptly with the last loaded snapshot.
            if (watchSelected) delay = 250;
          } catch (cause: unknown) {
            if (signal.aborted || denied(cause)) throw cause;
            await load();
          }
        } else {
          await load();
          if (watchSelected) delay = 0;
        }
      } catch (cause: unknown) {
        if (signal.aborted) return;
        if (denied(cause)) {
          shouldRefresh = false;
          setSnapshot(undefined);
        }
        const detail = axios.isAxiosError(cause) ? cause.response?.data?.detail : null;
        setError(typeof detail === 'string' ? detail : cause instanceof Error ? cause.message : 'Unable to load workflow logs');
      } finally {
        if (!signal.aborted) {
          setLoading(false);
          if (shouldRefresh) timer = window.setTimeout(() => void refreshRun(), delay);
        }
      }
    };

    void refreshRun();
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [workflowId, selectedId, scope, revision, token]);

  const sameScope = snapshot?.scope === scope && Boolean(token);
  return {
    workflow: sameScope ? snapshot.workflow : null,
    runs: sameScope ? snapshot.runs : [],
    execution: sameScope ? snapshot.execution : null,
    error,
    loading,
    refresh,
  };
}

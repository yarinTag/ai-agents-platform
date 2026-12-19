import { isAxiosError } from 'axios';
import { api } from './httpClient';
import { readSseFrames } from './sseFrames';
import type { SseFrame } from './sseFrames';

export class WorkflowActivityAccessError extends Error {
  constructor(readonly status: number) {
    super('Access to this workflow execution is no longer available.');
  }
}

type Activity = { cursor: string; active: boolean };
const MAX_FRAME = 16_384;

function decodeFrame({ name: event, id = '', data }: SseFrame): Activity | undefined {
  if (event !== 'activity' && event !== 'access_revoked') return;
  const value: unknown = JSON.parse(data);
  if (!value || typeof value !== 'object') throw new Error('Invalid workflow activity data.');
  const payload = value as Record<string, unknown>;
  if (event === 'access_revoked') {
    if (payload.status === 401 || payload.status === 403 || payload.status === 404) {
      throw new WorkflowActivityAccessError(payload.status);
    }
    throw new Error('Invalid workflow activity access response.');
  }
  if (payload.cursor !== id || !/^[a-f0-9]{64}$/.test(id) || typeof payload.active !== 'boolean') {
    throw new Error('Invalid workflow activity position.');
  }
  return { cursor: id, active: payload.active };
}

export async function streamWorkflowActivity(
  executionId: string,
  cursor: string | undefined,
  signal: AbortSignal,
  onActivity: (activity: Activity) => Promise<void>,
) {
  const response = await api.get<ReadableStream<Uint8Array>>(
    `/api/v1/workflows/executions/${encodeURIComponent(executionId)}/stream`,
    {
      adapter: 'fetch', responseType: 'stream', signal, timeout: 0,
      headers: { Accept: 'text/event-stream', ...(cursor ? { 'Last-Event-ID': cursor } : {}) },
    },
  ).catch(async error => {
    if (isAxiosError(error)) {
      const body = error.response?.data as ReadableStream<Uint8Array> | undefined;
      await body?.cancel?.().catch(() => undefined);
    }
    throw error;
  });
  if (!String(response.headers['content-type'] ?? '').toLowerCase().startsWith('text/event-stream')) {
    await response.data?.cancel?.().catch(() => undefined);
    throw new Error('Workflow activity stream is unavailable.');
  }
  let receivedActivity = false;
  for await (const frame of readSseFrames(response.data, signal, MAX_FRAME)) {
    const activity = decodeFrame(frame);
    if (!activity) continue;
    receivedActivity = true;
    await onActivity(activity);
    if (!activity.active) return;
  }
  if (!signal.aborted && !receivedActivity) throw new Error('Workflow activity stream closed without a snapshot.');
}

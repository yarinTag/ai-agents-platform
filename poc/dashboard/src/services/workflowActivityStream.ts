import { api } from './httpClient';

export class WorkflowActivityAccessError extends Error {
  constructor(readonly status: number) {
    super('Access to this workflow execution is no longer available.');
  }
}

type Activity = { cursor: string; active: boolean };
const MAX_FRAME = 16_384;

function decodeFrame(frame: string): Activity | undefined {
  let event = '';
  let id = '';
  const data: string[] = [];
  for (const line of frame.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim();
    if (line.startsWith('id:')) id = line.slice(3).trim();
    if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
  }
  if (event !== 'activity' && event !== 'access_revoked') return;
  const value: unknown = JSON.parse(data.join('\n'));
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
      adapter: 'fetch', responseType: 'stream', signal, timeout: 30_000,
      headers: { Accept: 'text/event-stream', ...(cursor ? { 'Last-Event-ID': cursor } : {}) },
    },
  );
  const reader = response.data.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let pending = '';
  let receivedActivity = false;
  try {
    if (!String(response.headers['content-type'] ?? '').toLowerCase().startsWith('text/event-stream')) {
      throw new Error('Workflow activity stream is unavailable.');
    }
    while (!signal.aborted) {
      const { value, done } = await reader.read();
      if (done) {
        if (pending || decoder.decode()) throw new Error('Incomplete workflow activity frame.');
        if (!receivedActivity) throw new Error('Workflow activity stream closed without a snapshot.');
        return;
      }
      pending = (pending + decoder.decode(value, { stream: true })).replace(/\r\n/g, '\n');
      let end: number;
      while ((end = pending.indexOf('\n\n')) !== -1) {
        if (end > MAX_FRAME) throw new Error('Workflow activity frame is too large.');
        const activity = decodeFrame(pending.slice(0, end));
        pending = pending.slice(end + 2);
        if (activity && !signal.aborted) {
          receivedActivity = true;
          await onActivity(activity);
          if (!activity.active) return;
        }
      }
      if (pending.length > MAX_FRAME) throw new Error('Workflow activity frame is too large.');
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

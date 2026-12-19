import { isAxiosError } from 'axios';
import { api } from './httpClient';
import { readSseFrames } from './sseFrames';
import { decodeTaskTraceFrame } from './taskTraceFrames';
import type { TraceEntry } from './taskTraceFrames';

export async function streamConversationTask(
  taskId: string, conversationId: string, cursor: string | undefined, signal: AbortSignal,
  onReady: () => void, onPosition: (cursor: string, entry?: TraceEntry) => void,
): Promise<'closed' | 'reset' | 'denied'> {
  try {
    const response = await api.get<ReadableStream<Uint8Array>>(
      `/api/v1/tasks/${encodeURIComponent(taskId)}/events`,
      {
        params: { conversation_id: conversationId },
        adapter: 'fetch', responseType: 'stream', signal, timeout: 30_000,
        headers: { Accept: 'text/event-stream', ...(cursor ? { 'Last-Event-ID': cursor } : {}) },
      },
    );
    if (!String(response.headers['content-type'] ?? '').toLowerCase().startsWith('text/event-stream')) {
      await response.data.cancel().catch(() => undefined);
      throw new Error('Task trace stream is unavailable.');
    }
    let ready = false;
    for await (const frame of readSseFrames(response.data, signal, 1_048_576)) {
      const result = decodeTaskTraceFrame(frame, taskId, cursor);
      if (!result) continue;
      if (result.kind === 'ready') {
        ready = true;
        onReady();
      } else if (!ready) throw new Error('Task trace did not establish its identity.');
      else if (result.kind === 'position') {
        cursor = result.cursor;
        onPosition(cursor, result.entry);
      } else return result.kind;
    }
    throw new Error('Task trace stream disconnected.');
  } catch (error) {
    if (isAxiosError(error) && error.response) {
      const status = error.response.status;
      if ([401, 403, 404, 409].includes(status)) {
        const body = error.response.data as ReadableStream<Uint8Array> | undefined;
        await body?.cancel?.().catch(() => undefined);
        if (status !== 409) return 'denied';
        if (cursor) return 'reset';
      }
    }
    throw error;
  }
}

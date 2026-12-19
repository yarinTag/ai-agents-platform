import type { SseFrame } from './sseFrames';

const CURSOR = /^([1-9][0-9]{0,8}):[a-f0-9]{64}$/;
const VISIBLE_TYPES = new Set([
  'model_progress', 'reasoning_summary', 'assistant_note', 'assistant_preview', 'assistant',
  'tool_started', 'tool_finished', 'tool_use', 'tool_result',
]);

export type TraceEntry = { cursor: string; event: Record<string, unknown> };
type TraceFrame =
  | { kind: 'ready' | 'reset' | 'closed' | 'denied' }
  | { kind: 'position'; cursor: string; entry?: TraceEntry };

export function decodeTaskTraceFrame(frame: SseFrame, taskId: string, previous?: string): TraceFrame | undefined {
  if (frame.name === 'heartbeat' || frame.name === 'update') return;
  const payload: unknown = JSON.parse(frame.data);
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw new Error('Invalid task trace data.');
  const event = payload as Record<string, unknown>;
  if (frame.name === 'access_revoked' && (event.status === 401 || event.status === 403 || event.status === 404)) {
    return { kind: 'denied' };
  }
  if (event.run_id === taskId) {
    if (frame.name === 'connected') return { kind: 'ready' };
    if (frame.name === 'reset') return { kind: 'reset' };
    if (frame.name === 'close') return { kind: 'closed' };
  }
  const position = frame.id?.match(CURSOR);
  const prior = previous?.match(CURSOR);
  if (!position || event._run_id !== taskId || Number(position[1]) !== (prior ? Number(prior[1]) : 0) + 1) {
    throw new Error('Invalid task trace position.');
  }
  const cursor = position[0];
  const visible = typeof event.type === 'string' && VISIBLE_TYPES.has(event.type);
  return { kind: 'position', cursor, entry: visible ? { cursor, event } : undefined };
}

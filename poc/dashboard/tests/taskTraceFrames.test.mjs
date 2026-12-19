import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readSseFrames } from '../src/services/sseFrames.ts';
import { decodeTaskTraceFrame } from '../src/services/taskTraceFrames.ts';

const cursor = position => `${position}:${'a'.repeat(64)}`;
const frame = (type, position, task = 'task-a') => ({
  name: 'event', id: cursor(position), data: JSON.stringify({ _run_id: task, type }),
});

test('trace advances across hidden events while displaying only scoped activity', () => {
  assert.deepEqual(decodeTaskTraceFrame(frame('system', 1), 'task-a'),
    { kind: 'position', cursor: cursor(1), entry: undefined });
  assert.deepEqual(decodeTaskTraceFrame(frame('tool_finished', 2), 'task-a', cursor(1)),
    { kind: 'position', cursor: cursor(2), entry: {
      cursor: cursor(2), event: { _run_id: 'task-a', type: 'tool_finished' },
    } });
  assert.throws(() => decodeTaskTraceFrame(frame('tool_finished', 2, 'task-b'), 'task-a', cursor(1)), /position/);
  assert.throws(() => decodeTaskTraceFrame(frame('tool_finished', 3), 'task-a', cursor(1)), /position/);
  assert.throws(() => decodeTaskTraceFrame(frame('tool_finished', 1), 'task-a', cursor(1)), /position/);
});

test('access changes clear the trace and foreign resets are rejected', () => {
  assert.deepEqual(decodeTaskTraceFrame({ name: 'access_revoked', data: '{"status":404}' }, 'task-a'),
    { kind: 'denied' });
  const reset = { name: 'reset', id: '', data: '{"run_id":"task-a"}' };
  assert.deepEqual(decodeTaskTraceFrame(reset, 'task-a'), { kind: 'reset' });
  assert.throws(() => decodeTaskTraceFrame(reset, 'task-b'), /position/);
});

test('framing keeps split UTF-8 and CRLF intact', async () => {
  const utf8 = new TextEncoder().encode('id: 1\r\nevent: event\r\ndata: {"text":"עברית"}\r\n\r\n');
  const stream = new ReadableStream({ start(controller) {
    for (const value of utf8) controller.enqueue(Uint8Array.of(value));
    controller.close();
  } });
  const frames = [];
  for await (const item of readSseFrames(stream, new AbortController().signal, 4096)) frames.push(item);
  assert.deepEqual(frames, [{ name: 'event', id: '1', data: '{"text":"עברית"}' }]);
});

test('aborting a pending reader cancels its previous conversation body', async () => {
  let cancelled = false;
  const stream = new ReadableStream({ cancel() { cancelled = true; } });
  const controller = new AbortController();
  const reader = readSseFrames(stream, controller.signal, 4096);
  const pending = reader.next();
  controller.abort();
  assert.equal((await pending).done, true);
  assert.equal(cancelled, true);
});

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { describeToolCall, groupToolTimeline } from '../src/components/workflows/toolTimeline.ts';

const a = 'a'.repeat(32);
const b = 'b'.repeat(32);

test('pairs exact observed identities across interleaved calls with the same name', () => {
  const events = [
    { type: 'tool_started', tool_call_id: a, name: 'Read', input_preview: 'first.txt' },
    { type: 'assistant_note', text: 'Between calls' },
    { type: 'tool_started', tool_call_id: b, name: 'Read' },
    { type: 'tool_finished', tool_call_id: b, outcome: 'returned', output_preview: 'second' },
    { type: 'tool_finished', tool_call_id: a, outcome: 'failed', duration_ms: 15 },
  ];
  const timeline = groupToolTimeline(events, ['p1', 'p2', 'p3', 'p4', 'p5']);
  assert.deepEqual(timeline.map(x => x.key), [`observed:${a}`, 'p2', `observed:${b}`]);
  assert.equal(describeToolCall(timeline[0].call, true).state, 'failed');
  assert.equal(describeToolCall(timeline[0].call, true).elapsed, 15);
  assert.equal(describeToolCall(timeline[2].call, true).output, 'second');
});

test('attaches connector evidence without duplicating the call', () => {
  const events = [
    { type: 'tool_started', tool_call_id: a, name: 'mcp__github__read' },
    { type: 'tool_finished', tool_call_id: a, outcome: 'returned', diff: { patch: 'change' } },
    { type: 'tool_use', tool_call_id: a, id: 'provider-call', input: { number: 3 } },
    { type: 'tool_result', tool_call_id: a, tool_use_id: 'provider-call', content: 'response' },
  ];
  const timeline = groupToolTimeline(events);
  assert.equal(timeline.length, 1);
  const call = describeToolCall(timeline[0].call, true);
  assert.deepEqual({ input: call.input, evidence: call.evidence, diff: call.diff },
    { input: { number: 3 }, evidence: 'response', diff: { patch: 'change' } });
});

test('preserves ambiguous provider records separately and handles partial history honestly', () => {
  const request = { type: 'tool_use', id: 'sdk-id', phase: 'started', name: 'Read', _timestamp: 1 };
  const result = { type: 'tool_result', tool_use_id: 'sdk-id', is_error: true, _timestamp: 1.25 };
  const completed = describeToolCall(groupToolTimeline([request, result])[0].call, true);
  assert.equal(completed.state, 'failed');
  assert.equal(completed.elapsed, 250);
  assert.equal(describeToolCall(groupToolTimeline([request])[0].call, false).state, 'unknown');
  assert.equal(describeToolCall(groupToolTimeline([request])[0].call, true).state, 'running');
  assert.equal(describeToolCall(groupToolTimeline([result])[0].call, false).state, 'failed');
  assert.deepEqual(groupToolTimeline([request, result, request]).map(x => x.kind), ['event', 'event', 'event']);
  assert.deepEqual(groupToolTimeline([
    { type: 'tool_started', tool_call_id: a, name: 'Read', turn: 1 },
    { type: 'tool_finished', tool_call_id: a, name: 'Write', turn: 1, outcome: 'failed' },
  ]).map(x => x.kind), ['event', 'event']);
});

export type RuntimeEvent = Record<string, unknown>;
type ToolSlots = {
  started?: RuntimeEvent;
  finished?: RuntimeEvent;
  request?: RuntimeEvent;
  result?: RuntimeEvent;
};
type ToolGroup = ToolSlots & { key: string; ambiguous: boolean };
type TimelineEntry =
  | { kind: 'event'; event: RuntimeEvent; key: string | number }
  | { kind: 'tool'; call: ToolSlots; key: string };

function toolSlot(event: RuntimeEvent): keyof ToolSlots | undefined {
  switch (event.type) {
    case 'tool_started': return 'started';
    case 'tool_finished': return 'finished';
    case 'tool_use': return 'request';
    case 'tool_result': return 'result';
  }
}

function toolKey(event: RuntimeEvent, slot: keyof ToolSlots): string | undefined {
  if (typeof event.tool_call_id === 'string' && /^[a-f0-9]{32}$/.test(event.tool_call_id)) {
    return `observed:${event.tool_call_id}`;
  }
  const providerId = slot === 'request' ? event.id : slot === 'result' ? event.tool_use_id : undefined;
  if (typeof providerId === 'string' && providerId.length > 0 && providerId.length <= 256) {
    return `provider:${providerId}`;
  }
}

export function groupToolTimeline(events: RuntimeEvent[], eventKeys?: string[]): TimelineEntry[] {
  const groups = new Map<string, ToolGroup>();
  const keys = events.map(event => {
    const slot = toolSlot(event);
    if (!slot) return;
    const key = toolKey(event, slot);
    if (!key) return;
    let group = groups.get(key);
    if (!group) {
      group = { key, ambiguous: false };
      groups.set(key, group);
    }
    if (group[slot]) group.ambiguous = true;
    else group[slot] = event;
    return key;
  });
  const emitted = new Set<string>();
  const timeline: TimelineEntry[] = [];
  events.forEach((event, index) => {
    const key = keys[index];
    const group = key ? groups.get(key) : undefined;
    const mismatched = group?.started && group.finished
      && (group.started.name !== group.finished.name && group.finished.name !== undefined
        || group.started.turn !== group.finished.turn && group.finished.turn !== undefined);
    if (!group || group.ambiguous || mismatched) timeline.push({ kind: 'event', event, key: eventKeys?.[index] ?? index });
    else if (!emitted.has(group.key)) {
      emitted.add(group.key);
      timeline.push({ kind: 'tool', call: group, key: group.key });
    }
  });
  return timeline;
}

export function describeToolCall(call: ToolSlots, active: boolean) {
  const { started, finished, request, result } = call;
  const state = typeof finished?.outcome === 'string' ? finished.outcome
    : request?.phase === 'denied' ? 'permission_required'
    : result ? (result.is_error === true ? 'failed' : 'returned')
    : active && (started || request?.phase === 'started') ? 'running' : 'unknown';
  const elapsed = typeof finished?.duration_ms === 'number' && finished.duration_ms >= 0
    ? finished.duration_ms
    : typeof request?._timestamp === 'number' && typeof result?._timestamp === 'number'
      && result._timestamp >= request._timestamp
      ? Math.round((result._timestamp - request._timestamp) * 1000) : undefined;
  return {
    name: started?.name ?? finished?.name ?? request?.name,
    state, elapsed,
    input: started?.input_preview ?? request?.input,
    output: finished?.output_preview ?? result?.content,
    truncated: finished?.output_truncated === true,
    outputCallId: finished?.output_available === true && typeof finished.tool_call_id === 'string'
      ? finished.tool_call_id : undefined,
    diff: finished?.diff,
    evidence: result?.content,
    timestamp: started?._timestamp ?? request?._timestamp ?? finished?._timestamp ?? result?._timestamp,
  };
}

import { PrResultEvidence } from './PrEvidence';
import { UnifiedDiffView } from './UnifiedDiffView';
import { RuntimeMarkdown } from '../common/RuntimeMarkdown';
import { ToolCallCard } from './ToolCallCard';
import type { ToolOutputScope } from './ToolOutputPages';
import { groupToolTimeline, type RuntimeEvent } from './toolTimeline';
import React, { useState } from 'react';
import { Button, Space, Tag, Typography } from 'antd';
import { LoadingOutlined } from '@ant-design/icons';
import { asCostSummary, formatCost } from '../../services/workflowCosts';
import { useWorkflowRunText } from '../../i18n/workflowRun';
import { useTranslation } from '../../i18n';

const { Text } = Typography;

const preStyle: React.CSSProperties = { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 320, overflow: 'auto', fontSize: 12, margin: '4px 0 0' };
const asRecord = (value: unknown): RuntimeEvent => (value && typeof value === 'object' ? value as RuntimeEvent : {});
const clip = (value: string, limit = 160) => (value.length > limit ? `${value.slice(0, limit)}…` : value);
const text = (value: unknown) => (typeof value === 'string' ? value : value == null ? '' : JSON.stringify(value));

/** Runtime event kinds emitted by the CLI stream, the Direct API worker and the executor. */
export enum EventKind {
  Stderr = 'stderr',
  Raw = 'raw',
  Error = 'error',
  Result = 'result',
  ToolUse = 'tool_use',
  ToolResult = 'tool_result',
  ToolStarted = 'tool_started',
  ToolFinished = 'tool_finished',
  ScriptExit = 'script_exit',
  Assistant = 'assistant',
  AssistantNote = 'assistant_note',
  AssistantPreview = 'assistant_preview',
  ReasoningSummary = 'reasoning_summary',
  ModelProgress = 'model_progress',
  Usage = 'usage',
  User = 'user',
  System = 'system',
  ExecutionBackend = 'execution_backend',
  CompletionValidation = 'completion_validation',
  ConversationTransport = 'conversation_transport',
  EndOfOutput = 'end_of_output',
  Unknown = 'event',
}

const KNOWN_KINDS = new Set<string>(Object.values(EventKind));
const toKind = (value: unknown): EventKind =>
  (typeof value === 'string' && KNOWN_KINDS.has(value) ? value as EventKind : EventKind.Unknown);

const COLORS: Partial<Record<EventKind, string>> = {
  [EventKind.Error]: 'error', [EventKind.Stderr]: 'warning', [EventKind.Result]: 'success',
  [EventKind.ToolUse]: 'processing', [EventKind.ToolResult]: 'cyan', [EventKind.Assistant]: 'purple',
  [EventKind.AssistantNote]: 'purple',
  [EventKind.AssistantPreview]: 'purple',
  [EventKind.ToolStarted]: 'processing', [EventKind.ToolFinished]: 'cyan',
  [EventKind.ReasoningSummary]: 'geekblue',
  [EventKind.ModelProgress]: 'processing',
  [EventKind.Usage]: 'gold',
  [EventKind.CompletionValidation]: 'warning',
};

interface EventDescription { kind: EventKind; label: string; summary: string; detail?: string }

/** Long text is clipped for the row; the full text is offered only when clipping lost something. */
const withDetail = (kind: EventKind, label: string, full: string, limit = 160): EventDescription => ({
  kind, label, summary: clip(full.split('\n')[0] || '', limit),
  detail: full.includes('\n') || full.length > limit ? full : undefined,
});

const messageText = (event: RuntimeEvent) => {
  const parts = asRecord(event.message).content;
  if (!Array.isArray(parts)) return '';
  return parts.map(part => {
    const item = asRecord(part);
    switch (item.type) {
      case 'text': return text(item.text);
      case 'tool_use': return `→ ${text(item.name)}`;
      case 'tool_result': return `← ${clip(text(item.content), 80)}`;
      default: return '';
    }
  }).filter(Boolean).join(' ');
};

/** One-line summary plus optional full text for each runtime event shape the runners emit. */
export const describeEvent = (event: RuntimeEvent, locale = 'en'): EventDescription => {
  const kind = toKind(event.type);
  // Unrecognized types keep their own label so new runtime events stay identifiable.
  const label = kind === EventKind.Unknown ? String(event.type || EventKind.Unknown) : kind;
  switch (kind) {
    case EventKind.Usage:
      return withDetail(kind, 'Usage & cost',
        `Call ${text(event.turn)}: ${text(event.input_tokens)} input / ${text(event.output_tokens)} output tokens · ${event.cost_usd == null ? 'Price unavailable' : '$' + Number(event.cost_usd).toFixed(6)} (${text(event.source)})\n` +
        `Run: ${formatCost(asCostSummary(event.cost_summary), 0, locale)}\nSession total: ${formatCost(asCostSummary(event.session_cost_summary), 0, locale)}`);
    case EventKind.ReasoningSummary:
      return event.status === 'available' || event.status === 'streaming'
        ? { kind, label, summary: '', detail: text(event.content) }
        : withDetail(kind, label, 'The provider did not return a visible reasoning summary for this turn.');
    case EventKind.ModelProgress:
      return { kind, label, summary: '' };
    case EventKind.Stderr:
    case EventKind.Raw:
      return withDetail(kind, label, text(event.content));
    case EventKind.Error:
      return withDetail(kind, label, text(asRecord(event.error).message) || 'Unknown error');
    case EventKind.Result: {
      const reported = event.total_cost_usd;
      const summary = asCostSummary(event.cost_summary);
      const cost = summary ? ` · ${formatCost(summary, 0, locale)}` : typeof reported === 'number' ? ` · $${reported.toFixed(6)}` : '';
      const shown = event.is_error ? EventKind.Error : kind;  // Failed results read as errors.
      const described = withDetail(shown, shown, text(event.result));
      return { ...described, summary: described.summary + cost };
    }
    case EventKind.ToolUse: {
      const input = text(event.input);
      return { kind, label, summary: `${text(event.name)} ${clip(input, 120)}`, detail: input.length > 120 ? input : undefined };
    }
    case EventKind.ToolResult:
      return withDetail(kind, label, text(event.content));
    case EventKind.ToolStarted:
      return { kind, label, summary: text(event.name) };
    case EventKind.ToolFinished:
      return { kind, label, summary: `${text(event.name)} · ${text(event.duration_ms)} ms` };
    case EventKind.ScriptExit:
      return { kind, label, summary: text(event.exit_code) };
    case EventKind.Assistant:
    case EventKind.User:
      return withDetail(kind, label, messageText(event) || kind);
    case EventKind.AssistantNote:
      return withDetail(kind, label, text(event.text) + (event.truncated ? '…' : ''));
    case EventKind.AssistantPreview:
      return { kind, label, summary: '' };
    case EventKind.ConversationTransport:
      return withDetail(kind, 'Conversation transport',
        `${text(event.mode)} · ${text(event.messages_sent)} messages · ${text(event.request_bytes)} bytes${event.reason ? ' · ' + text(event.reason) : ''}`);
    case EventKind.CompletionValidation:
      return withDetail(kind, 'Completion validation',
        `${text(event.error_code)} · attempt ${text(event.attempt)}: ${text(event.message)}\n${text(event.candidate_preview)}`);
    case EventKind.ExecutionBackend:
      return { kind, label: 'Execution engine', summary: `${text(event.backend)} · ${text(event.transport)}` };
    case EventKind.System:
      return { kind, label, summary: event.session_id ? `session ${text(event.session_id)}` : text(event.subtype) || label };
    case EventKind.EndOfOutput:
      return { kind, label, summary: 'Process output ended' };
    case EventKind.Unknown:
      return { kind, label, summary: clip(JSON.stringify(event)) };
    default: {
      const unhandled: never = kind;
      return { kind: EventKind.Unknown, label: String(unhandled), summary: clip(JSON.stringify(event)) };
    }
  }
};

const EventRow: React.FC<{ event: RuntimeEvent; showRaw: boolean; active: boolean }> = ({ event, showRaw, active }) => {
  const copy = useWorkflowRunText();
  const { locale } = useTranslation();
  const [open, setOpen] = useState<'none' | 'detail' | 'raw'>('none');
  const { kind, label, summary, detail } = describeEvent(event, locale);
  const assistantText = kind === EventKind.Assistant ? messageText(event)
    : kind === EventKind.AssistantNote || kind === EventKind.AssistantPreview ? text(event.text) : '';
  const outcome = event.outcome;
  const toolLabels = {
    returned: copy.toolReturned, failed: copy.toolFailed,
    permission_required: copy.toolPermissionRequired, interrupted: copy.toolInterrupted,
  };
  const displayLabel = kind === EventKind.AssistantPreview && event.complete !== true ? copy.assistantPreview
    : kind === EventKind.AssistantNote || kind === EventKind.AssistantPreview ? copy.assistantNote
    : kind === EventKind.ModelProgress
    ? (event.phase === 'generating' ? copy.modelGenerating : copy.modelResponding)
    : kind === EventKind.ReasoningSummary ? copy.reasoning
    : kind === EventKind.ScriptExit ? copy.scriptExit
    : kind === EventKind.ToolStarted ? copy.toolStarted
    : kind === EventKind.ToolFinished && typeof outcome === 'string'
      && Object.prototype.hasOwnProperty.call(toolLabels, outcome)
      ? toolLabels[outcome as keyof typeof toolLabels] : label;
  const color = kind === EventKind.ScriptExit ? (event.status === 'COMPLETED' ? 'success' : 'error')
    : kind === EventKind.ToolFinished && outcome === 'failed' ? 'error' : COLORS[kind] || 'default';
  const reasoningLive = active && kind === EventKind.ReasoningSummary && event.status === 'streaming';
  const reasoningDuration = kind === EventKind.ReasoningSummary && event.status === 'available'
    && typeof event.duration_ms === 'number' && Number.isSafeInteger(event.duration_ms) && event.duration_ms >= 0
    && (event.duration_source === 'observed_blocks' || event.duration_source === 'observed_deltas')
    ? `${event.duration_source === 'observed_blocks' ? copy.reasoningObservedTime : copy.reasoningObservedSpan} · ${event.duration_ms.toLocaleString(locale)} ms`
    : '';
  const time = typeof event._timestamp === 'number' ? new Date(event._timestamp * 1000).toLocaleTimeString(locale) : '';
  return <div style={{ padding: '4px 0', borderBottom: '1px solid rgba(128,128,128,0.15)' }}>
    <Space size={6} align="start" wrap style={{ width: '100%' }}>
      <Text type="secondary" style={{ fontFamily: 'monospace', fontSize: 11, minWidth: 72, display: 'inline-block' }}>{time}</Text>
      <Tag color={color} icon={reasoningLive ? <LoadingOutlined spin /> : undefined} style={{ marginInlineEnd: 0 }}>{displayLabel}</Tag>
      {reasoningDuration && <Text type="secondary" style={{ fontSize: 11 }}>{reasoningDuration}</Text>}
      {!assistantText && <Text style={{ fontSize: 12, overflowWrap: 'anywhere' }}>{summary}</Text>}
      {detail && !assistantText && <Button size="small" type="link" onClick={() => setOpen(open === 'detail' ? 'none' : 'detail')}>{open === 'detail' ? copy.less : copy.more}</Button>}
      {showRaw && <Button size="small" type="link" onClick={() => setOpen(open === 'raw' ? 'none' : 'raw')}>{open === 'raw' ? copy.hideJson : 'JSON'}</Button>}
    </Space>
    {kind === EventKind.ToolResult && <PrResultEvidence value={event.content} />}
    {kind === EventKind.ToolFinished && <UnifiedDiffView value={event.diff} />}
    {assistantText && <div style={{ marginBlockStart: 4, maxHeight: 320, overflow: 'auto', fontSize: 12 }}>
      <RuntimeMarkdown source={assistantText} preserveStructuredOutput />
      {event.truncated === true && <Text type="secondary">…</Text>}
    </div>}
    {open === 'detail' && <pre style={preStyle}>{detail}</pre>}
    {open === 'raw' && <pre style={preStyle}>{JSON.stringify(event, null, 2)}</pre>}
  </div>;
};

export const StepEventTimeline: React.FC<{
  events: RuntimeEvent[]; eventKeys?: string[]; showRaw?: boolean; active?: boolean;
  outputScope?: ToolOutputScope;
}> = ({
  events, eventKeys, showRaw = true, active = false, outputScope,
}) => {
  const copy = useWorkflowRunText();
  if (!events.length) return <Text type="secondary">{copy.noEvents}</Text>;
  const timeline = groupToolTimeline(events, eventKeys);
  const previews = new Map<string, string | number>();
  timeline.forEach(entry => {
    if (entry.kind === 'event' && (entry.event.type === EventKind.AssistantPreview || entry.event.type === EventKind.ReasoningSummary)
      && typeof entry.event.preview_id === 'string') previews.set(entry.event.preview_id, entry.key);
  });
  return <div style={{ maxHeight: 420, overflow: 'auto' }}>
    {timeline.map(entry => {
      if (entry.kind === 'tool') {
        return <ToolCallCard key={entry.key} call={entry.call} active={active} showRaw={showRaw} outputScope={outputScope} />;
      }
      const { event, key } = entry;
      if ((event.type === EventKind.AssistantPreview || event.type === EventKind.ReasoningSummary)
        && typeof event.preview_id === 'string') {
        return previews.get(event.preview_id) === key
          ? <EventRow key={`preview-${event.preview_id}`} event={event} showRaw={showRaw} active={active} /> : null;
      }
      return <EventRow key={key} event={event} showRaw={showRaw} active={active} />;
    })}
  </div>;
};

export default StepEventTimeline;

import { useState } from 'react';
import { Button, Space, Tag, Typography } from 'antd';
import { ApiOutlined, CodeOutlined, EditOutlined, FileAddOutlined, FileTextOutlined,
  FolderOpenOutlined, LoadingOutlined, SearchOutlined, ToolOutlined } from '@ant-design/icons';
import { useTranslation } from '../../i18n';
import { useWorkflowRunText } from '../../i18n/workflowRun';
import { PrResultEvidence } from './PrEvidence';
import { UnifiedDiffView } from './UnifiedDiffView';
import { describeToolCall } from './toolTimeline';
import { ToolOutputPages, type ToolOutputScope } from './ToolOutputPages';

type ToolCall = Parameters<typeof describeToolCall>[0];
const pane = { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 260, overflow: 'auto', fontSize: 12 } as const;

const TOOL_ICONS = {
  Read: <FileTextOutlined aria-hidden="true" />,
  Write: <FileAddOutlined aria-hidden="true" />,
  Edit: <EditOutlined aria-hidden="true" />,
  Bash: <CodeOutlined aria-hidden="true" />,
  Glob: <FolderOpenOutlined aria-hidden="true" />,
  Grep: <SearchOutlined aria-hidden="true" />,
};

function toolIcon(name: unknown) {
  if (typeof name === 'string' && Object.prototype.hasOwnProperty.call(TOOL_ICONS, name)) {
    return TOOL_ICONS[name as keyof typeof TOOL_ICONS];
  }
  return typeof name === 'string' && name.startsWith('mcp__')
    ? <ApiOutlined aria-hidden="true" /> : <ToolOutlined aria-hidden="true" />;
}

function formatValue(value: unknown): string {
  if (value == null) return '';
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2);
}

export function ToolCallCard({ call, active, showRaw, outputScope }: {
  call: ToolCall; active: boolean; showRaw: boolean; outputScope?: ToolOutputScope;
}) {
  const copy = useWorkflowRunText();
  const { locale } = useTranslation();
  const [raw, setRaw] = useState(false);
  const { name, state, elapsed, input, output, diff, evidence, truncated, timestamp, outputCallId } = describeToolCall(call, active);
  const labels = {
    running: copy.toolRunning, returned: copy.toolReturned, failed: copy.toolFailed,
    permission_required: copy.toolPermissionRequired, interrupted: copy.toolInterrupted, unknown: copy.toolUnknown,
  };
  const label = Object.prototype.hasOwnProperty.call(labels, state)
    ? labels[state as keyof typeof labels] : copy.toolUnknown;
  const color = state === 'running' ? 'processing' : state === 'failed' ? 'error'
    : state === 'returned' ? 'success' : state === 'permission_required' || state === 'interrupted' ? 'warning' : 'default';
  const parameters = formatValue(input);
  const result = formatValue(output);
  const time = typeof timestamp === 'number' ? new Date(timestamp * 1000).toLocaleTimeString(locale) : '';
  return <div style={{ paddingBlock: 5, borderBottom: '1px solid rgba(128,128,128,0.15)' }}>
    <Space size={6} wrap>
      {time && <Typography.Text type="secondary" style={{ fontSize: 11 }}>{time}</Typography.Text>}
      {toolIcon(name)}
      <Typography.Text strong style={{ fontSize: 12 }}>{typeof name === 'string' ? name : copy.toolCall}</Typography.Text>
      <Tag color={color} icon={state === 'running' ? <LoadingOutlined spin aria-hidden="true" /> : undefined}
        style={{ marginInlineEnd: 0 }}>{label}</Tag>
      {elapsed !== undefined && Number.isFinite(elapsed) && <Typography.Text type="secondary" style={{ fontSize: 11 }}>
        {elapsed.toLocaleString(locale)} ms
      </Typography.Text>}
      {showRaw && <Button size="small" type="link" onClick={() => setRaw(previous => !previous)}>
        {raw ? copy.hideJson : 'JSON'}
      </Button>}
    </Space>
    {parameters && <details><summary>{copy.toolParameters}</summary><pre style={pane}>{parameters}</pre></details>}
    {(result || truncated) && <details>
      <summary>{copy.toolOutput}</summary>
      <pre style={pane}>{result}</pre>
      {truncated && <Typography.Text type="secondary">{copy.toolOutputTruncated}</Typography.Text>}
    </details>}
    {outputScope && outputCallId && <ToolOutputPages
      key={JSON.stringify([outputScope.executionId, outputScope.stepId, outputCallId])}
      {...outputScope} callId={outputCallId} />}
    {evidence != null && <PrResultEvidence value={evidence} />}
    <UnifiedDiffView value={diff} />
    {raw && <pre style={pane}>{JSON.stringify(call, null, 2)}</pre>}
  </div>;
}

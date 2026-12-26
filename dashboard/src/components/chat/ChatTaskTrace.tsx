import { useEffect, useRef, useState } from 'react';
import { Typography } from 'antd';
import { StepEventTimeline } from '../workflows/StepEventTimeline';
import { streamConversationTask } from '../../services/taskTraceStream';
import type { TraceEntry } from '../../services/taskTraceFrames';
import { useWorkflowRunText } from '../../i18n/workflowRun';

type TraceStatus = 'connecting' | 'live' | 'reconnecting' | 'closed' | 'denied';
const HISTORY_LIMIT = 160;

export function ChatTaskTrace({ taskId, conversationId, onTerminal }: {
  taskId: string; conversationId: string; onTerminal: () => void;
}) {
  const copy = useWorkflowRunText();
  const [entries, setEntries] = useState<TraceEntry[]>([]);
  const [status, setStatus] = useState<TraceStatus>('connecting');
  const terminal = useRef(onTerminal);
  terminal.current = onTerminal;

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cursor: string | undefined;
    let delay = 750;

    const connect = async () => {
      try {
        const outcome = await streamConversationTask(taskId, conversationId, cursor, signal,
          () => {
            if (!signal.aborted) setStatus('live');
          },
          (position, entry) => {
            if (signal.aborted) return;
            cursor = position;
            delay = 750;
            if (entry) setEntries(previous => [...previous.slice(1 - HISTORY_LIMIT), entry]);
          });
        if (signal.aborted) return;
        if (outcome === 'closed') {
          setStatus('closed');
          terminal.current();
          return;
        }
        setEntries([]);
        cursor = undefined;
        if (outcome === 'denied') {
          setStatus('denied');
          return;
        }
      } catch {
        if (signal.aborted) return;
      }
      setStatus('reconnecting');
      timer = setTimeout(connect, delay);
      delay = Math.min(delay * 2, 6_000);
    };

    void connect();
    return () => {
      controller.abort();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [conversationId, taskId]);

  const statusText = {
    connecting: copy.traceConnecting, live: copy.live, reconnecting: copy.traceReconnecting,
    closed: copy.finished, denied: copy.traceDenied,
  };
  return <section aria-label={copy.events} style={{ minWidth: 0 }}>
    <Typography.Text strong>{copy.events}</Typography.Text>
    <Typography.Text type="secondary" aria-live="polite" style={{ marginInlineStart: 8 }}>
      {statusText[status]}
    </Typography.Text>
    {entries.length > 0 && <StepEventTimeline
      events={entries.map(entry => entry.event)} eventKeys={entries.map(entry => entry.cursor)}
      showRaw={false} active={status === 'live'}
    />}
  </section>;
}

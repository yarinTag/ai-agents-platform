export type SseFrame = { name: string; id?: string; data: string };

function decodeFrame(frame: string): SseFrame {
  const data: string[] = [];
  let name = 'message';
  let id: string | undefined;
  for (const line of frame.split('\n')) {
    if (line.startsWith('event:')) name = line.slice(6).trim();
    else if (line.startsWith('id:')) id = line.slice(3).trim();
    else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
  }
  return { name, id, data: data.join('\n') };
}

export async function* readSseFrames(
  stream: ReadableStream<Uint8Array>, signal: AbortSignal, maxFrame: number,
): AsyncGenerator<SseFrame> {
  const reader = stream.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  const abort = () => { void reader.cancel().catch(() => undefined); };
  signal.addEventListener('abort', abort, { once: true });
  let pending = '';
  try {
    while (!signal.aborted) {
      const { value, done } = await reader.read();
      if (signal.aborted) return;
      if (done) {
        if (pending || decoder.decode()) throw new Error('Incomplete SSE frame.');
        return;
      }
      pending = (pending + decoder.decode(value, { stream: true })).replace(/\r\n/g, '\n');
      let end: number;
      while ((end = pending.indexOf('\n\n')) !== -1 && !signal.aborted) {
        if (end > maxFrame) throw new Error('SSE frame is too large.');
        const frame = decodeFrame(pending.slice(0, end));
        pending = pending.slice(end + 2);
        if (frame.data) yield frame;
      }
      if (pending.length > maxFrame) throw new Error('SSE frame is too large.');
    }
  } finally {
    signal.removeEventListener('abort', abort);
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

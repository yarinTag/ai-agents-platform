"""Frame and account hosted SSE before releasing the terminal event."""
import json

USAGE_FIELDS = ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')
MAX_RESPONSE = 16_000_000


def project_usage(usage):
    if not isinstance(usage, dict) or any(type(usage.get(key)) is not int or usage[key] < 0
                                          for key in USAGE_FIELDS[:2]):
        raise ValueError('Hosted usage counters are missing or invalid.')
    if any(type(usage.get(key, 0)) is not int or usage.get(key, 0) < 0 for key in USAGE_FIELDS[2:]):
        raise ValueError('Hosted cache usage counters are invalid.')
    return {key: usage.get(key, 0) for key in USAGE_FIELDS}


def sse_frames(chunks):
    """Keep wire framing while decoding only complete, bounded UTF-8 events."""
    pending = bytearray()
    frame = bytearray()
    data = []
    name = None
    size = 0
    for chunk in chunks:
        size += len(chunk)
        if size > MAX_RESPONSE:
            raise ValueError('Hosted response exceeded its size limit.')
        pending.extend(chunk)
        cursor = 0
        while (newline := pending.find(b'\n', cursor)) != -1:
            frame.extend(pending[cursor:newline + 1])
            line = bytes(pending[cursor:newline]).removesuffix(b'\r')
            cursor = newline + 1
            if line.startswith(b'data:'):
                data.append(line[5:].removeprefix(b' '))
            elif line.startswith(b'event:'):
                if name is not None:
                    raise ValueError('Hosted stream repeats an event name.')
                name = line[6:].removeprefix(b' ').decode('utf-8')
            elif not line:
                if data:
                    event = json.loads(b'\n'.join(data).decode('utf-8'))
                    if (not isinstance(event, dict) or not isinstance(event.get('type'), str)
                            or (name is not None and name != event['type'])):
                        raise ValueError('Hosted stream event is malformed.')
                    yield bytes(frame), event
                data.clear()
                frame.clear()
                name = None
        del pending[:cursor]
    if pending or frame:
        raise ValueError('Hosted stream ended with a partial event.')


class StreamUsage:
    def __init__(self):
        self.usage = None
        self.output_updated = False
        self.ended = False

    def observe(self, event):
        kind = event['type']
        if kind == 'ping':
            return
        if self.ended or kind == 'error':
            raise ValueError('Hosted stream failed or sent data after its terminal event.')
        if kind == 'message_start':
            message = event.get('message')
            if self.usage is not None or not isinstance(message, dict):
                raise ValueError('Invalid hosted message start.')
            self.usage = project_usage(message.get('usage'))
        elif self.usage is None:
            raise ValueError('Hosted stream has no message start.')
        elif kind == 'message_delta':
            usage = event.get('usage')
            if not isinstance(usage, dict) or 'output_tokens' not in usage:
                raise ValueError('Hosted stream delta has no output usage.')
            for key in USAGE_FIELDS:
                if key in usage:
                    value = usage[key]
                    if type(value) is not int or value < self.usage[key]:
                        raise ValueError('Hosted usage counters are not cumulative.')
                    self.usage[key] = value
            self.output_updated = True
        elif kind == 'message_stop':
            if not self.output_updated:
                raise ValueError('Hosted stream has no terminal usage.')
            self.ended = True

    def complete(self):
        if not self.ended:
            raise ValueError('Hosted stream ended before terminal usage.')
        return self.usage


class _ThinkingSummary:
    def __init__(self, timing):
        self.blocks = set()
        self.parts = []
        self.size = 0
        self.timing = timing

    def _append(self, text):
        if not isinstance(text, str) or not text:
            return None
        self.size += len(text)
        if self.size <= 16_000:
            self.parts.append(text)
            return text
        self.parts.clear()

    def observe(self, event):
        kind, index = event['type'], event.get('index')
        if type(index) is not int or not 0 <= index < 256:
            return
        if kind == 'content_block_start':
            block = event.get('content_block')
            if isinstance(block, dict) and block.get('type') == 'thinking':
                self.blocks.add(index)
                if self.timing is not None:
                    self.timing.block_started(index)
                return self._append(block.get('thinking', ''))
        elif kind == 'content_block_stop':
            if index in self.blocks and self.timing is not None:
                self.timing.block_finished(index)
            self.blocks.discard(index)
        elif kind == 'content_block_delta' and index in self.blocks:
            delta = event.get('delta')
            if isinstance(delta, dict) and delta.get('type') == 'thinking_delta':
                return self._append(delta.get('thinking'))


def forward_stream(chunks, send, settle, on_progress=None, on_reasoning=None, *, on_reasoning_delta=None,
                   reasoning_timing=None):
    """Forward provisional frames and release message_stop only after settlement."""
    usage = StreamUsage()
    terminal = None
    generating = False
    reasoning = _ThinkingSummary(reasoning_timing) if on_reasoning else None
    for frame, event in sse_frames(chunks):
        usage.observe(event)
        if reasoning is not None:
            delta = reasoning.observe(event)
            if delta and on_reasoning_delta is not None:
                on_reasoning_delta(delta)
        if event['type'] == 'message_stop':
            terminal = frame
        elif terminal is None:
            if on_progress is not None:
                if event['type'] == 'message_start':
                    on_progress('responding')
                elif not generating and event['type'] == 'content_block_delta':
                    on_progress('generating')
                    generating = True
            send(frame)
    settle(usage.complete())
    if reasoning is not None and reasoning.parts and not reasoning.blocks:
        on_reasoning(''.join(reasoning.parts))
    send(terminal)

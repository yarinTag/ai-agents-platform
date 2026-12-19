"""Bounded assembly of an Anthropic Messages SSE response."""
import json
from .sse_payloads import SSELimitError, sse_payloads

_MAX_BLOCKS = 256
_DELTA_FIELDS = {
    'text_delta': ('text', 'text'),
    'thinking_delta': ('thinking', 'thinking'),
    'signature_delta': ('thinking', 'signature'),
    'input_json_delta': ('tool_use', 'partial_json'),
}


class AnthropicStreamError(ValueError):
    """A dispatched stream did not finish with a usable response."""


def _invalid():
    return AnthropicStreamError('Anthropic stream ended without a valid complete message.')


def _events(chunks):
    try:
        for payload in sse_payloads(chunks):
            try:
                event = json.loads(payload.decode('utf-8'))
            except (ValueError, RecursionError) as exc:
                raise _invalid() from exc
            if not isinstance(event, dict) or not isinstance(event.get('type'), str):
                raise _invalid()
            yield event
    except SSELimitError as exc:
        raise _invalid() from exc


class _Message:
    def __init__(self, notify, on_text, on_reasoning, timing):
        self.notify = notify
        self.on_text = on_text
        self.on_reasoning = on_reasoning
        self.timing = timing
        self.message = None
        self.blocks = []
        self.open_index = None
        self.fragments = {}
        self.text_started = False
        self.usage = {}
        self.final_output_usage = False
        self.stop_reason = None
        self.last_progress = None

    def _usage(self, values):
        if not isinstance(values, dict):
            raise _invalid()
        for name in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'):
            if name not in values:
                continue
            value = values[name]
            if type(value) is not int or value < self.usage.get(name, 0):
                raise _invalid()
            self.usage[name] = value

    def _progress(self, phase):
        if self.notify is not None and self.last_progress != phase:
            self.notify(phase)
            self.last_progress = phase

    def _start(self, event):
        message = event.get('message')
        if (self.message is not None or not isinstance(message, dict) or message.get('content') != []
                or message.get('role') != 'assistant' or not isinstance(message.get('id'), str)):
            raise _invalid()
        self._usage(message.get('usage'))
        self.message = message
        self._progress('responding')

    def _block_start(self, event):
        index = event.get('index')
        block = event.get('content_block')
        if (self.stop_reason is not None or self.open_index is not None or type(index) is not int
                or index != len(self.blocks) or index >= _MAX_BLOCKS or not isinstance(block, dict)
                or not isinstance(block.get('type'), str)):
            raise _invalid()
        self.blocks.append(block.copy())
        self.open_index = index
        self.fragments = {}
        if block['type'] == 'thinking':
            initial = block.get('thinking', '')
            if not isinstance(initial, str):
                raise _invalid()
            if self.timing is not None:
                self.timing.block_started(index)
            if self.on_reasoning is not None and initial:
                self.on_reasoning(initial)
        if self.on_text is not None and block['type'] == 'text':
            initial = block.get('text', '')
            if not isinstance(initial, str):
                raise _invalid()
            self.on_text(('\n' if self.text_started else '') + initial)
            self.text_started = True

    def _current_block(self, event):
        index = event.get('index')
        if self.open_index is None or type(index) is not int or index != self.open_index:
            raise _invalid()
        return self.blocks[index]

    def _block_delta(self, event):
        block = self._current_block(event)
        delta = event.get('delta')
        if not isinstance(delta, dict) or not isinstance(delta.get('type'), str):
            raise _invalid()
        fields = _DELTA_FIELDS.get(delta['type'])
        if fields is None:
            # Unknown mutations cannot be silently omitted from private continuation.
            raise _invalid()
        block_type, name = fields
        value = delta.get(name)
        if block['type'] != block_type or not isinstance(value, str):
            raise _invalid()
        self.fragments.setdefault(name, []).append(value)
        self._progress('generating')
        if self.on_text is not None and name == 'text':
            self.on_text(value)
        if self.on_reasoning is not None and name == 'thinking':
            self.on_reasoning(value)

    def _block_stop(self, event):
        block = self._current_block(event)
        for name, parts in self.fragments.items():
            if name == 'partial_json':
                try:
                    if any(parts):
                        block['input'] = json.loads(''.join(parts))
                except (ValueError, RecursionError) as exc:
                    raise _invalid() from exc
            else:
                initial = block.get(name, '')
                if not isinstance(initial, str):
                    raise _invalid()
                block[name] = initial + ''.join(parts)
        if block['type'] == 'tool_use' and (not isinstance(block.get('input'), dict)
                or not isinstance(block.get('id'), str) or not isinstance(block.get('name'), str)):
            raise _invalid()
        if self.timing is not None and block['type'] == 'thinking':
            self.timing.block_finished(self.open_index)
        self.open_index = None

    def consume(self, event):
        kind = event['type']
        if kind == 'error':
            raise AnthropicStreamError('Anthropic reported an error during streaming.')
        if kind == 'message_start':
            self._start(event)
        elif kind == 'ping':
            pass
        elif self.message is None:
            raise _invalid()
        elif kind == 'content_block_start':
            self._block_start(event)
        elif kind == 'content_block_delta':
            self._block_delta(event)
        elif kind == 'content_block_stop':
            self._block_stop(event)
        elif kind == 'message_delta':
            delta = event.get('delta')
            if self.open_index is not None or not isinstance(delta, dict):
                raise _invalid()
            reason = delta.get('stop_reason')
            if reason is not None:
                if not isinstance(reason, str) or (self.stop_reason is not None and reason != self.stop_reason):
                    raise _invalid()
                self.stop_reason = reason
            usage = event.get('usage', {})
            self._usage(usage)
            self.final_output_usage |= 'output_tokens' in usage
        elif kind == 'message_stop':
            if (self.open_index is not None or not self.stop_reason or not self.final_output_usage
                    or 'input_tokens' not in self.usage):
                raise _invalid()
            return dict(self.message, content=self.blocks, usage=self.usage, stop_reason=self.stop_reason)
        return None


def assemble_anthropic_message(chunks, notify=None, on_text=None, on_reasoning=None, *, timing=None):
    message = _Message(notify, on_text, on_reasoning, timing)
    for event in _events(chunks):
        result = message.consume(event)
        if result is not None:
            return result
    raise _invalid()

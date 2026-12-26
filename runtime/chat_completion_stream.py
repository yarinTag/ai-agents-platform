"""Accumulate a single OpenAI-compatible Chat Completions SSE answer."""
import json

from .sse_payloads import sse_payloads

_FINISH_REASONS = {'stop', 'length', 'tool_calls', 'content_filter', 'refusal'}
_REASONING_FRAGMENTS = {'text', 'summary', 'data', 'signature'}


class ChatCompletionStreamError(ValueError):
    pass


def _invalid():
    return ChatCompletionStreamError('Chat Completions stream ended without a valid complete response.')


class _Completion:
    def __init__(self, progress, on_text, on_reasoning, timing):
        self.progress, self.on_text = progress, on_text
        self.on_reasoning = on_reasoning
        self.timing = timing
        self.fragments = {}
        self.tools = {}
        self.reasoning = []
        self.indexed_reasoning = {}
        self.metadata = {}
        self.usage = None
        self.final_usage = False
        self.finish_reason = None
        self.started = False
        self.generating = False

    def _tool(self, delta):
        index = delta.get('index') if isinstance(delta, dict) else None
        if type(index) is not int or not 0 <= index < 256 or delta.get('type') not in (None, 'function'):
            raise _invalid()
        tool = self.tools.setdefault(index, {'id': None, 'type': 'function', 'function': {}})
        identifier = delta.get('id')
        if identifier is not None:
            if not isinstance(identifier, str) or tool['id'] not in (None, identifier):
                raise _invalid()
            tool['id'] = identifier
        fields = delta.get('function', {})
        if not isinstance(fields, dict):
            raise _invalid()
        for name in ('name', 'arguments'):
            if fields.get(name) is not None:
                if not isinstance(fields[name], str):
                    raise _invalid()
                tool['function'].setdefault(name, []).append(fields[name])

    def _reasoning_detail(self, value):
        if not isinstance(value, dict) or not isinstance(value.get('type'), str):
            raise _invalid()
        visible_field = {'reasoning.summary': 'summary', 'reasoning.text': 'text'}.get(value['type'])
        visible = bool(visible_field and isinstance(value.get(visible_field), str) and value[visible_field])
        index = value.get('index')
        if index is None:
            if any(value.get(field) is not None and not isinstance(value[field], str)
                   for field in _REASONING_FRAGMENTS):
                raise _invalid()
            self.reasoning.append(value)
            return visible
        if type(index) is not int or not 0 <= index < 256:
            raise _invalid()
        key = (index, value['type'])
        if key not in self.indexed_reasoning:
            self.indexed_reasoning[key] = {}
            self.reasoning.append(self.indexed_reasoning[key])
        item = self.indexed_reasoning[key]
        for field, part in value.items():
            if field in _REASONING_FRAGMENTS and part is not None:
                if not isinstance(part, str):
                    raise _invalid()
                item.setdefault(field, []).append(part)
            elif part is not None:
                if field in item and item[field] != part:
                    raise _invalid()
                item[field] = part
        return visible

    def _delta(self, delta):
        if not isinstance(delta, dict) or delta.get('role') not in (None, 'assistant') or delta.get('function_call'):
            raise _invalid()
        for field in ('content', 'reasoning', 'reasoning_content', 'refusal'):
            value = delta.get(field)
            if value is None:
                continue
            if not isinstance(value, str):
                raise _invalid()
            self.fragments.setdefault(field, []).append(value)
            if field == 'content' and self.on_text and value:
                self.on_text(value)
        visible = delta.get('reasoning_content') or delta.get('reasoning')
        if self.on_reasoning and visible:
            self.on_reasoning(visible)
        visible_detail = False
        for field, observe in (('tool_calls', self._tool), ('reasoning_details', self._reasoning_detail)):
            values = delta.get(field)
            if values is not None:
                if not isinstance(values, list):
                    raise _invalid()
                for value in values:
                    if field == 'reasoning_details':
                        visible_detail = observe(value) or visible_detail
                    else:
                        observe(value)
        if self.timing is not None and (visible or visible_detail):
            self.timing.visible_delta()

    def observe(self, event):
        if not isinstance(event, dict) or event.get('error') is not None:
            raise _invalid()
        for key in ('id', 'model'):
            value = event.get(key)
            if value is not None:
                if not isinstance(value, str) or not value or self.metadata.get(key, value) != value:
                    raise _invalid()
                self.metadata[key] = value
        choices = event.get('choices')
        if not isinstance(choices, list) or len(choices) > 1:
            raise _invalid()
        if not self.started and self.progress:
            self.progress('responding')
        self.started = True
        if choices:
            choice = choices[0]
            if (not isinstance(choice, dict) or type(choice.get('index')) is not int
                    or choice['index'] != 0 or self.finish_reason is not None):
                raise _invalid()
            delta = choice.get('delta', {})
            if delta and not self.generating and self.progress:
                self.progress('generating')
                self.generating = True
            finish = choice.get('finish_reason')
            self._delta({} if delta is None and finish is not None else delta)
            if finish is not None:
                if not isinstance(finish, str) or finish not in _FINISH_REASONS:
                    raise _invalid()
                self.finish_reason = finish
        usage = event.get('usage')
        if usage is not None:
            if not isinstance(usage, dict):
                raise _invalid()
            for key in ('prompt_tokens', 'completion_tokens'):
                value = usage.get(key)
                if type(value) is not int or value < (self.usage or {}).get(key, 0):
                    raise _invalid()
            self.usage = usage
            self.final_usage |= self.finish_reason is not None

    def finish(self):
        if self.finish_reason is None or not self.final_usage or not self.metadata.get('id'):
            raise _invalid()
        raw = {'role': 'assistant', 'content': None, **{key: ''.join(parts) for key, parts in self.fragments.items()}}
        finish_reason = 'refusal' if raw.get('refusal') else self.finish_reason
        if finish_reason == 'tool_calls':
            if not self.tools or sorted(self.tools) != list(range(len(self.tools))):
                raise _invalid()
            tools = []
            identifiers = set()
            for index in range(len(self.tools)):
                candidate = self.tools[index]
                function = {key: ''.join(parts) for key, parts in candidate['function'].items()}
                identifier = candidate['id']
                if not identifier or identifier in identifiers or not function.get('name') or 'arguments' not in function:
                    raise _invalid()
                identifiers.add(identifier)
                tools.append({**candidate, 'function': function})
            raw['tool_calls'] = tools
        elif self.tools and finish_reason == 'stop':
            raise _invalid()
        if self.reasoning:
            raw['reasoning_details'] = [{
                key: ''.join(value) if key in _REASONING_FRAGMENTS and isinstance(value, list) else value
                for key, value in item.items()
            } for item in self.reasoning]
        return {**self.metadata, 'usage': self.usage,
                'choices': [{'message': raw, 'finish_reason': finish_reason}]}


def assemble_chat_completion(chunks, progress=None, on_text=None, on_reasoning=None, *, timing=None):
    completion = _Completion(progress, on_text, on_reasoning, timing)
    try:
        for payload in sse_payloads(chunks):
            if payload == b'[DONE]':
                return completion.finish()
            completion.observe(json.loads(payload.decode('utf-8')))
    except ChatCompletionStreamError:
        raise
    except (ValueError, RecursionError) as exc:
        raise _invalid() from exc
    raise _invalid()

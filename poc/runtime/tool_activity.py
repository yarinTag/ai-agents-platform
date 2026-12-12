"""Observe authorized tool dispatch and project content-free history."""
import json
import re
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass

from .completion_validation import redact_candidate
from .tool_diff import preview_path

TOOL_ACTIVITY_EVENTS = frozenset({'tool_started', 'tool_finished'})
_TOOL_NAME = re.compile(r'[a-zA-Z0-9_.:-]{1,128}')
_CALL_ID = re.compile(r'[0-9a-f]{32}')
_OUTCOMES = {'returned', 'failed', 'permission_required', 'interrupted'}
_OUTPUT_BYTES = 30_000
_INPUT_FIELDS = {
    'Read': ('file_path',), 'Write': ('file_path',), 'Edit': ('file_path',),
    'Glob': ('pattern',), 'Grep': ('path', 'pattern'), 'Bash': ('command', 'timeout'),
}


def project_tool_activity(event):
    """Allow only the content-free activity contract into the replay feed."""
    if not isinstance(event, dict):
        return None
    kind, name, call_id, turn = (event.get(key) for key in ('type', 'name', 'tool_call_id', 'turn'))
    if (not isinstance(kind, str) or kind not in TOOL_ACTIVITY_EVENTS
            or not isinstance(name, str) or not _TOOL_NAME.fullmatch(name)
            or not isinstance(call_id, str) or not _CALL_ID.fullmatch(call_id)
            or type(turn) is not int or not 1 <= turn <= 40):
        return None
    activity = {'type': kind, 'name': name, 'tool_call_id': call_id, 'turn': turn}
    timestamp = event.get('_timestamp')
    if type(timestamp) in (int, float) and 0 < timestamp < 253402300800:
        activity['_timestamp'] = timestamp
    if kind == 'tool_finished':
        outcome, duration = event.get('outcome'), event.get('duration_ms')
        if not isinstance(outcome, str) or outcome not in _OUTCOMES or type(duration) is not int or duration < 0:
            return None
        activity.update(outcome=outcome, duration_ms=duration)
    return activity


def retain_tool_activity(events):
    return [activity for event in events if (activity := project_tool_activity(event)) is not None]


def _bounded_text(text, limit):
    data = text.encode('utf-8', errors='replace')
    return data[:limit].decode('utf-8', errors='ignore'), len(data) > limit


def _input_preview(name, inputs, redact):
    fields = {}
    for key in _INPUT_FIELDS.get(name, ()):
        value = inputs.get(key)
        if key in ('file_path', 'path'):
            value = preview_path(value)
        if isinstance(value, str):
            fields[key] = _bounded_text(redact_candidate(redact(value)), 1024)[0]
        elif type(value) is int and key == 'timeout':
            fields[key] = value
    return json.dumps(fields, ensure_ascii=False, indent=2) if fields else None


@dataclass
class ToolObservation:
    call_id: str
    diff: dict | None = None
    output: str | None = None
    output_truncated: bool = False

    def __call__(self, value):
        self.diff = value

    def record_output(self, value, redact):
        if isinstance(value, str):
            self.output, self.output_truncated = _bounded_text(redact_candidate(redact(value)), _OUTPUT_BYTES)


@asynccontextmanager
async def observe_tool_call(name, turn, emit, *, inputs=None, redact=str):
    observation = ToolObservation(uuid.uuid4().hex)
    identity = {'tool_call_id': observation.call_id, 'name': name, 'turn': turn}
    event = {'type': 'tool_started', **identity}
    if isinstance(inputs, dict) and (preview := _input_preview(name, inputs, redact)) is not None:
        event['input_preview'] = preview
    started = time.monotonic_ns()
    emit(event)
    outcome = 'interrupted'

    try:
        yield observation
    except PermissionError:
        outcome = 'permission_required'
        raise
    except Exception:
        outcome = 'failed'
        raise
    else:
        outcome = 'returned'
    finally:
        event = {
            'type': 'tool_finished',
            **identity,
            'outcome': outcome,
            'duration_ms': (time.monotonic_ns() - started) // 1_000_000,
        }
        if outcome == 'returned':
            if observation.diff is not None:
                event['diff'] = observation.diff
            if observation.output is not None:
                event.update(output_preview=observation.output, output_truncated=observation.output_truncated)
        emit(event)

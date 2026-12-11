"""Content-free observations around dispatch to an authorized Direct API tool."""
import re
import time
import uuid
from contextlib import asynccontextmanager

TOOL_ACTIVITY_EVENTS = frozenset({'tool_started', 'tool_finished'})
_TOOL_NAME = re.compile(r'[a-zA-Z0-9_.:-]{1,128}')
_CALL_ID = re.compile(r'[0-9a-f]{32}')
_OUTCOMES = {'returned', 'failed', 'permission_required', 'interrupted'}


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


@asynccontextmanager
async def observe_tool_call(name, turn, emit):
    identity = {'tool_call_id': uuid.uuid4().hex, 'name': name, 'turn': turn}
    started = time.monotonic_ns()
    emit({'type': 'tool_started', **identity})
    outcome = 'interrupted'
    diff = None

    def record_diff(value):
        nonlocal diff
        diff = value

    try:
        yield record_diff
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
        if outcome == 'returned' and diff is not None:
            event['diff'] = diff
        emit(event)

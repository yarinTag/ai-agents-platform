"""Publish bounded run activity through the injected platform event service."""
import hashlib
import logging
import re

from .tool_activity import project_tool_activity

logger = logging.getLogger(__name__)
_BACKENDS = {'direct_api', 'claude_code', 'sandbox_runner'}
_MODEL_PHASES = {'responding', 'generating'}
_TOOL_NAME = re.compile(r'[A-Za-z0-9_.:-]{1,128}')


def _project(event, hosted):
    kind = event.get('type')
    if kind == 'execution_backend' and event.get('backend') in _BACKENDS:
        return 'execution.started', {'backend': event['backend']}
    if kind == 'model_progress' and event.get('phase') in _MODEL_PHASES:
        return 'agent.thinking', {'phase': event['phase']}
    if kind == 'reasoning_summary' and event.get('status') in ('available', 'not_returned'):
        return 'execution.thought', {'status': event['status']}
    if kind in ('assistant_note', 'assistant') or (kind == 'assistant_preview' and event.get('complete') is True):
        return 'execution.output', {}

    if not hosted:
        activity = project_tool_activity(event)
        if activity is None:
            return None
        activity.pop('type')
        activity.pop('_timestamp', None)
        return ('execution.tool.start' if kind == 'tool_started' else 'execution.tool.end'), activity

    if kind == 'tool_use' and event.get('phase') == 'started':
        name, identifier = event.get('name'), event.get('id')
        if isinstance(name, str) and _TOOL_NAME.fullmatch(name) and isinstance(identifier, str) and 1 <= len(identifier) <= 128:
            return 'execution.tool.start', {'name': name, 'tool_call_id': _hosted_tool_id(identifier)}
    if kind == 'tool_result':
        identifier = event.get('tool_use_id')
        if isinstance(identifier, str) and 1 <= len(identifier) <= 128:
            return 'execution.tool.end', {'tool_call_id': _hosted_tool_id(identifier),
                                          'outcome': 'failed' if event.get('is_error') is True else 'returned'}
    return None


def _hosted_tool_id(identifier):
    return hashlib.sha256(identifier.encode()).hexdigest()


def publish_runtime_activity(emit, run, event, *, hosted=False):
    """Publish typed metadata only. The task log owns sensitive event content."""
    if emit is None or not run.organization_id:
        return
    try:
        activity = _project(event, hosted)
        if activity is not None:
            event_type, payload = activity
            turn = event.get('turn')
            if type(turn) is int and 1 <= turn <= 40:
                payload['turn'] = turn
            emit(event_type=event_type, payload=payload, agent_id=run.agent_id,
                 task_id=run.run_id, project_id=run.project_id, parent_task_id=run.parent_task_id,
                 source='runtime_activity')
    except Exception:
        logger.debug('Runtime activity publication failed for task %s', run.run_id, exc_info=True)

"""Immutable server-owned task principal metadata, separate from model output."""
import json


FIELDS = {'version', 'task_id', 'agent_id', 'project_id', 'organization_id',
          'initiator_id', 'department_id'}


def validate_context(context):
    if (not isinstance(context, dict) or set(context) != FIELDS
            or type(context.get('version')) is not int or context['version'] != 1):
        raise ValueError('Invalid task read context format.')
    for key in FIELDS - {'version'}:
        value = context[key]
        if value is None and key in {'project_id', 'initiator_id', 'department_id'}:
            continue
        if not isinstance(value, str) or not value:
            raise ValueError('Invalid task read context identity.')
    return context


def decode_context(encoded):
    def unique_pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate task read context field.')
            result[key] = value
        return result
    return validate_context(json.loads(encoded, object_pairs_hook=unique_pairs))


class TaskReadContextsRepository:
    def __init__(self, connection_factory):
        self._get_connection = connection_factory

    def bind_task_read_context(self, context, *, authorize):
        """Authorize under the writer lock before immutable first capture."""
        if not callable(authorize):
            raise TypeError('Task authorization must be callable.')
        validate_context(context)
        encoded = json.dumps(context, sort_keys=True, separators=(',', ':'))
        with self._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT * FROM task_runs WHERE run_id=?', (context['task_id'],)).fetchone()
            if (not row or row['status'] != 'queued' or row['parent_task_id'] or row['root_task_id']
                    or any(row[key] != context[key] for key in ('agent_id', 'project_id', 'organization_id'))
                    or authorize() is not True):
                raise PermissionError('Task read context admission denied.')
            previous = conn.execute('SELECT context_json FROM task_read_contexts WHERE task_id=?',
                                    (context['task_id'],)).fetchone()
            if previous:
                if previous['context_json'] != encoded:
                    raise PermissionError('Task read context cannot be rebound.')
                return
            conn.execute('INSERT INTO task_read_contexts(task_id,context_json) VALUES (?,?)',
                         (context['task_id'], encoded))

    def get_task_read_contexts(self, task_id):
        """All personal/service bindings across cycle-safe parent/root lineage."""
        with self._get_connection() as conn:
            rows = conn.execute('''WITH RECURSIVE lineage(run_id) AS (
                VALUES (?)
                UNION SELECT t.parent_task_id FROM task_runs t JOIN lineage l ON t.run_id=l.run_id
                    WHERE t.parent_task_id IS NOT NULL
                UNION SELECT t.root_task_id FROM task_runs t JOIN lineage l ON t.run_id=l.run_id
                    WHERE t.root_task_id IS NOT NULL)
                SELECT c.task_id,c.context_json FROM task_read_contexts c
                JOIN lineage l ON l.run_id=c.task_id ORDER BY c.task_id''', (task_id,)).fetchall()
        contexts = []
        for row in rows:
            context = decode_context(row['context_json'])
            if context['task_id'] != row['task_id']:
                raise ValueError('Task read context key differs from its identity.')
            contexts.append(context)
        return contexts

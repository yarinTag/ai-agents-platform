"""Durable cleanup observations for a resource-owned workflow task."""
import json
from .workflow_task_lineage import task_origins


TASK_CLEANUP_EVENT = 'workflow_task_cleanup_confirmed'


def record_task_cleanup(db, run):
    """Append only an exact terminal task observation from its trusted owner."""
    status = getattr(run.status, 'value', run.status)
    if not run.created_at or not run.ended_at or status not in ('completed', 'failed', 'cancelled'):
        return False
    created = run.created_at.isoformat()
    started = run.started_at.isoformat() if run.started_at else None
    ended = run.ended_at.isoformat()
    observation = json.dumps({'type': TASK_CLEANUP_EVENT, 'task_id': run.run_id,
        'created_at': created, 'started_at': started, 'ended_at': ended, 'status': status})
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        origins = task_origins(conn, run.run_id)
        if len(origins) != 1 or origins[0]['organization_id'] != run.organization_id:
            return False
        origin = origins[0]
        if not conn.execute('''SELECT 1 FROM workflow_resource_locks WHERE execution_id=?
                AND organization_id=? AND department_id=?''', (origin['id'], run.organization_id, origin['department_id'])).fetchone():
            return False
        return bool(conn.execute('''UPDATE task_runs SET events=json_insert(COALESCE(events,'[]'),'$[#]',json(?))
            WHERE run_id=? AND organization_id IS ? AND agent_id=? AND created_at=?
              AND started_at IS ? AND ended_at=? AND status=?
              AND (events IS NULL OR CASE WHEN json_valid(events) THEN json_type(events)='array' ELSE 0 END)
              AND NOT EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(task_runs.events) THEN task_runs.events ELSE '[]' END) j
                WHERE j.type='object' AND json(CASE WHEN j.type='object' THEN j.value ELSE '{}' END)=json(?))
            RETURNING run_id''',
            (observation, run.run_id, run.organization_id, run.agent_id,
             created, started, ended, status, observation)).fetchone())


# The observation is bound to the current task attempt, not just its reusable ID.
TASK_CLEANUP_CONFIRMED = '''EXISTS (
    SELECT 1 FROM json_each(CASE WHEN json_valid(t.events) THEN
        CASE WHEN json_type(t.events)='array' THEN t.events ELSE '[]' END ELSE '[]' END) j
    WHERE CASE WHEN j.type='object' THEN (
      json_extract(j.value,'$.type')='workflow_task_cleanup_confirmed'
      AND json_extract(j.value,'$.task_id')=t.run_id AND json_extract(j.value,'$.created_at')=t.created_at
      AND json_extract(j.value,'$.started_at') IS t.started_at AND json_extract(j.value,'$.ended_at')=t.ended_at
      AND json_extract(j.value,'$.status')=LOWER(t.status)) ELSE 0 END)'''

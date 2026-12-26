"""Durable, run-owned agent sessions and verified thread message admission."""
import json
import re
import time
from uuid import uuid4
from datetime import datetime, timezone

from integrations.identity_proofs import InvalidProof
from workflows.channel_trigger_dispatch import _rank
from workflows.channel_trigger_rules import sanitize_text
from .external_identities import resolve_user
from .workflow_session_sources import SessionConflict, authorize_source, initial_source, source_current

SESSION_ID = re.compile(r'api_[0-9a-f]{32}')
MAX_PENDING = 32


def is_hosted_session(session_id):
    from runtime.claude_hosted.session_wire import NATIVE_ID
    return isinstance(session_id, str) and session_id.startswith('sdk_') and bool(NATIVE_ID.fullmatch(session_id[4:]))


def initialize(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS workflow_agent_sessions (
        id TEXT PRIMARY KEY,
        execution_id TEXT NOT NULL REFERENCES workflow_executions(id) ON DELETE CASCADE,
        task_id TEXT NOT NULL UNIQUE REFERENCES task_runs(run_id) ON DELETE CASCADE,
        step_key TEXT NOT NULL, session_id TEXT NOT NULL,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL, workflow_revision INTEGER NOT NULL,
        initiator_id TEXT NOT NULL, binding_id TEXT NOT NULL, binding_revision INTEGER NOT NULL,
        connector_id TEXT NOT NULL, credential_version TEXT NOT NULL, account TEXT NOT NULL,
        channel_id TEXT NOT NULL, thread_id TEXT NOT NULL, expires_at INTEGER NOT NULL,
        provider TEXT NOT NULL DEFAULT 'slack', opened_at INTEGER NOT NULL DEFAULT 0,
        max_turns INTEGER NOT NULL, turns INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL CHECK (state IN ('WAITING','RESUMING','DONE_REQUESTED','CLOSED','REVOKED','EXPIRED')),
        UNIQUE(execution_id, step_key), UNIQUE(organization_id, session_id)
    )""")
    columns = {row[1] for row in connection.execute('PRAGMA table_info(workflow_agent_sessions)')}
    if 'provider' not in columns:
        connection.execute("ALTER TABLE workflow_agent_sessions ADD COLUMN provider TEXT NOT NULL DEFAULT 'slack'")
    if 'opened_at' not in columns:
        connection.execute('ALTER TABLE workflow_agent_sessions ADD COLUMN opened_at INTEGER NOT NULL DEFAULT 0')
    connection.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_session_thread_owner
        ON workflow_agent_sessions(organization_id,connector_id,account,channel_id,thread_id)
        WHERE state IN ('WAITING','RESUMING','DONE_REQUESTED')""")
    connection.execute("""CREATE TABLE IF NOT EXISTS workflow_agent_session_inputs (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        session_owner_id TEXT NOT NULL REFERENCES workflow_agent_sessions(id) ON DELETE CASCADE,
        source_event_id TEXT NOT NULL UNIQUE,
        organization_id TEXT NOT NULL, sender_subject TEXT NOT NULL, sender_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('MESSAGE','DONE')),
        text TEXT CHECK (length(text)<=2048),
        state TEXT NOT NULL CHECK(state IN ('QUEUED','CLAIMED','CONSUMED','REJECTED')),
        claim_token TEXT, received_at INTEGER NOT NULL
    )""")
    connection.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_session_input_pending
        ON workflow_agent_session_inputs(session_owner_id,state,sequence)""")
    connection.execute("""CREATE TABLE IF NOT EXISTS workflow_agent_session_checkpoints (
        owner_id TEXT PRIMARY KEY REFERENCES workflow_agent_sessions(id) ON DELETE CASCADE,
        checkpoint_json TEXT NOT NULL, pause_clean INTEGER NOT NULL DEFAULT 0, resumed INTEGER NOT NULL DEFAULT 0,
        input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
        cost_usd REAL NOT NULL DEFAULT 0
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS workflow_agent_turns (
        task_id TEXT NOT NULL REFERENCES task_runs(run_id) ON DELETE CASCADE,
        turn INTEGER NOT NULL, organization_id TEXT NOT NULL, created_at INTEGER NOT NULL,
        finished_at INTEGER, source_json TEXT, PRIMARY KEY(task_id,turn)
    )""")
    if 'source_json' not in {row[1] for row in connection.execute('PRAGMA table_info(workflow_agent_turns)')}:
        connection.execute('ALTER TABLE workflow_agent_turns ADD COLUMN source_json TEXT')


def validate_thread(db, workflow, config, user_id):
    with db._get_connection() as connection:
        authorize_source(connection, db, workflow, config, user_id)


def current_session_binding(connection, row, expected_status='WAITING_INPUT'):
    return bool(connection.execute("""SELECT 1 FROM workflow_executions x JOIN workflows w ON w.id=x.workflow_id
        JOIN workflow_step_runs s ON s.execution_id=x.id AND s.step_key=? AND s.task_run_id=?
        JOIN task_runs t ON t.run_id=s.task_run_id AND t.agent_id=s.agent_id
        JOIN workflow_execution_tool_contexts ctx ON ctx.execution_id=x.id
        WHERE x.id=? AND x.status=? AND w.revision=? AND w.organization_id=? AND w.department_id=?
          AND x.department_id=w.department_id AND t.organization_id=w.organization_id AND t.session_id=?
          AND json_extract(ctx.context_json,'$.initiator_id')=?
          AND json_extract(ctx.context_json,'$.workflow_revision')=w.revision""",
        (row['step_key'], row['task_id'], row['execution_id'], expected_status, row['workflow_revision'],
         row['organization_id'], row['department_id'], row['session_id'], row['initiator_id'])).fetchone()) and (
        _rank(connection, row['organization_id'], row['department_id'], row['initiator_id']) >= 2
        and (not is_hosted_session(row['session_id']) or _hosted_actor_bound(connection, row)))


def _current(connection, row, expected_status='WAITING_INPUT'):
    return current_session_binding(connection, row, expected_status) and source_current(connection, row)


def _hosted_actor_bound(connection, row):
    return bool(connection.execute("""SELECT 1 FROM workflow_agent_turns t JOIN external_identity_links l
        ON l.subject=json_extract(t.source_json,'$.initiator_subject')
        AND l.user_id=? AND l.connector_id=? AND l.provider=? AND l.account=? AND l.organization_id=?
        WHERE t.task_id=? AND t.turn=0""",
        (row['initiator_id'], row['connector_id'], row['provider'], row['account'],
         row['organization_id'], row['task_id'])).fetchone())


def open_wait(db, workflow, execution_id, step_key, task_id, session_id, initiator_id, config, *, checkpoint=None, now=None):
    """Open a verified thread after its persisted backend settles the initial turn."""
    from workflows.backend_policy import step_backend
    from workflows.parser import WorkflowParser
    from workflows.settings import validate_settings
    definition = WorkflowParser.from_json(workflow.definition_json)
    step = next((item for item in definition.steps if item.key == step_key), None)
    backend = step_backend(validate_settings(definition.settings), step).value if step else None
    hosted = is_hosted_session(session_id)
    now = int(time.time()) if now is None else now
    if not ((backend == 'claude_code' and hosted and checkpoint is not None)
            or (backend == 'direct_api' and isinstance(session_id, str) and SESSION_ID.fullmatch(session_id))):
        raise SessionConflict('Interactive workflow requires an exact session ID for its persisted backend.')
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        source = authorize_source(connection, db, workflow, config, initiator_id)
        row = {'id': 'wfs_' + uuid4().hex, 'execution_id': execution_id, 'task_id': task_id,
               'step_key': step_key, 'session_id': session_id, 'organization_id': workflow.organization_id,
               'department_id': workflow.department_id, 'workflow_revision': workflow.revision,
               'initiator_id': initiator_id, 'opened_at': now, **source,
               'expires_at': now + config.timeout_seconds, 'max_turns': config.max_turns}
        task = connection.execute('SELECT * FROM task_runs WHERE run_id=?', (task_id,)).fetchone()
        if not _current(connection, row, 'RUNNING') or not task or task['status'] not in ('completed', 'waiting_input'):
            raise SessionConflict('Interactive workflow task or its current authority changed.')
        created = connection.execute("""INSERT INTO workflow_agent_sessions
            (id,execution_id,task_id,step_key,session_id,organization_id,department_id,workflow_revision,
             initiator_id,binding_id,binding_revision,connector_id,credential_version,account,channel_id,
             thread_id,expires_at,max_turns,provider,opened_at,state)
            VALUES (:id,:execution_id,:task_id,:step_key,:session_id,:organization_id,:department_id,:workflow_revision,
             :initiator_id,:binding_id,:binding_revision,:connector_id,:credential_version,:account,:channel_id,
             :thread_id,:expires_at,:max_turns,:provider,:opened_at,'WAITING') ON CONFLICT DO NOTHING""", row).rowcount
        if not created:
            raise SessionConflict('This conversation already owns an interactive workflow session.')
        if checkpoint is not None:
            receipt = connection.execute('SELECT finished_at,source_json FROM workflow_agent_turns WHERE task_id=? AND turn=0',
                                         (task_id,)).fetchone()
            if (not receipt or receipt['finished_at'] is None or not receipt['source_json']
                    or json.loads(receipt['source_json']) != {'initiator_id': initiator_id, **source}):
                raise SessionConflict('The initial model turn has no settled receipt for the current conversation.')
            connection.execute("""INSERT INTO workflow_agent_session_checkpoints
                (owner_id,checkpoint_json,input_tokens,output_tokens,cost_usd) VALUES (?,?,?,?,?)""",
                (row['id'], json.dumps(checkpoint), task['input_tokens'], task['output_tokens'], task['cost_usd']))
        connection.execute("UPDATE workflow_executions SET status='WAITING_INPUT' WHERE id=?", (execution_id,))
        connection.execute("UPDATE workflow_step_runs SET status='WAITING_INPUT' WHERE execution_id=? AND task_run_id=?",
                           (execution_id, task_id))
        connection.commit()
        return row['id']


def stage_reply(connection, db, identity, verified_version, event_id, event, now):
    """Consume replies for a bound conversation before ordinary trigger routing."""
    organization, connector, provider, account = identity
    if not event.thread_id or event.event_type != 'MESSAGE':
        return False
    row = connection.execute("""SELECT * FROM workflow_agent_sessions
        WHERE organization_id=? AND connector_id=? AND provider=? AND account=? AND channel_id=? AND thread_id=?
        AND state IN ('WAITING','RESUMING','DONE_REQUESTED')""",
        (organization, connector, provider, account, event.channel_id, event.thread_id)).fetchone()
    if row is None:
        return False
    # Replies in an owned thread cannot fall through to generic workflow triggers.
    text = sanitize_text(event.text).strip()
    if (not text or not event.sender_id or row['state'] == 'DONE_REQUESTED'
            or row['expires_at'] <= now or row['credential_version'] != verified_version
            or (provider == 'github' and (event.occurred_at is None or event.occurred_at <= row['opened_at']))
            or not _current(connection, row)):
        return True
    try:
        sender = resolve_user(db, organization, connector, event.sender_id, connection=connection)
    except InvalidProof:
        return True
    if sender != row['initiator_id']:
        return True
    pending = connection.execute("""SELECT count(*),COALESCE(SUM(kind='DONE'),0) FROM workflow_agent_session_inputs
        WHERE session_owner_id=? AND state='QUEUED'""", (row['id'],)).fetchone()
    if pending[1]:
        return True
    kind = 'DONE' if event.text.strip(' \t\r\n') == '/done' else 'MESSAGE'
    if kind == 'MESSAGE' and (pending[0] >= MAX_PENDING or pending[0] + row['turns'] >= row['max_turns']):
        return True
    connection.execute("""INSERT INTO workflow_agent_session_inputs
        (session_owner_id,source_event_id,organization_id,sender_subject,sender_id,kind,text,state,received_at)
        VALUES (?,?,?,?,?,?,?,'QUEUED',?)""",
        (row['id'], event_id, organization, event.sender_id, sender, kind, text if kind == 'MESSAGE' else None, now))
    return True


def claim_input(db, identifier, *, now=None):
    """Reserve one message once; a dispatched message is never assumed safe to replay."""
    now = int(time.time()) if now is None else now
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute("SELECT * FROM workflow_agent_sessions WHERE id=? AND state='WAITING'",
                                 (identifier,)).fetchone()
        if row is None:
            return None
        if row['expires_at'] <= now or not _current(connection, row):
            state = 'EXPIRED' if row['expires_at'] <= now else 'REVOKED'
            _close_inputs(connection, identifier, state)
            connection.commit()
            return None
        message = connection.execute("""SELECT * FROM workflow_agent_session_inputs
            WHERE session_owner_id=? AND state='QUEUED' ORDER BY sequence LIMIT 1""", (identifier,)).fetchone()
        if message is None:
            return None
        try:
            sender = resolve_user(db, row['organization_id'], row['connector_id'], message['sender_subject'], connection=connection)
        except InvalidProof:
            sender = None
        if sender != row['initiator_id'] or message['sender_id'] != sender:
            connection.execute("UPDATE workflow_agent_session_inputs SET state='REJECTED',text=NULL WHERE sequence=?",
                               (message['sequence'],))
            connection.commit()
            return None
        done = message['kind'] == 'DONE'
        task = connection.execute('SELECT status FROM task_runs WHERE run_id=?', (row['task_id'],)).fetchone()
        if not task or task['status'] not in ('completed', 'waiting_input'):
            return None
        token = uuid4().hex
        connection.execute("UPDATE workflow_agent_session_inputs SET state='CLAIMED',claim_token=?,text=NULL WHERE sequence=?",
                           (token, message['sequence']))
        connection.execute('UPDATE workflow_agent_sessions SET state=?,turns=turns+? WHERE id=?',
                           ('DONE_REQUESTED' if done else 'RESUMING', 0 if done else 1, identifier))
        if not done:
            connection.execute("UPDATE task_runs SET status='queued',ended_at=NULL WHERE run_id=?", (row['task_id'],))
        connection.commit()
        return {'sequence': message['sequence'], 'claim_token': token, 'kind': message['kind'],
                'text': message['text'], 'task_id': row['task_id'], 'session_id': row['session_id'],
                'provider': row['provider']}


def _close_inputs(connection, session_id, state):
    connection.execute('UPDATE workflow_agent_sessions SET state=? WHERE id=?', (state, session_id))
    connection.execute("""UPDATE workflow_agent_session_inputs SET text=NULL,state='REJECTED'
        WHERE session_owner_id=? AND state IN ('QUEUED','CLAIMED')""", (session_id,))


def settle_input(db, identifier, sequence, token, *, finished=False):
    """Acknowledge only the owner and exact reserved input after a verified turn."""
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('SELECT * FROM workflow_agent_sessions WHERE id=?', (identifier,)).fetchone()
        expected = 'DONE_REQUESTED' if finished else 'RESUMING'
        if not row or row['state'] != expected or row['expires_at'] <= int(time.time()) or not _current(connection, row):
            return False
        task = connection.execute('SELECT * FROM task_runs WHERE run_id=?', (row['task_id'],)).fetchone()
        if not task or task['status'] not in ('completed', 'waiting_input'):
            return False
        checkpoint = connection.execute('SELECT 1 FROM workflow_agent_session_checkpoints WHERE owner_id=?',
                                        (identifier,)).fetchone()
        if checkpoint and not finished and not _turn_finished(connection, row['task_id'], row['turns']):
            return False
        claim = current_session_claim(connection, row, token)
        if not claim or claim['sequence'] != sequence or claim['kind'] != ('DONE' if finished else 'MESSAGE'):
            return False
        changed = connection.execute("""UPDATE workflow_agent_session_inputs SET state='CONSUMED'
            WHERE session_owner_id=? AND sequence=? AND claim_token=? AND state='CLAIMED'""",
            (identifier, sequence, token)).rowcount
        if not changed:
            return False
        if finished:
            _close_inputs(connection, identifier, 'CLOSED')
        else:
            connection.execute("UPDATE workflow_agent_sessions SET state='WAITING' WHERE id=?", (identifier,))
            if checkpoint:
                if is_hosted_session(row['session_id']):
                    connection.execute("""UPDATE workflow_agent_session_checkpoints SET input_tokens=?,
                        output_tokens=?,cost_usd=? WHERE owner_id=?""",
                        (task['input_tokens'], task['output_tokens'], task['cost_usd'], identifier))
                else:
                    connection.execute("""UPDATE workflow_agent_session_checkpoints SET input_tokens=input_tokens+?,
                        output_tokens=output_tokens+?,cost_usd=cost_usd+? WHERE owner_id=?""",
                        (task['input_tokens'], task['output_tokens'], task['cost_usd'], identifier))
        connection.commit()
        return True


def authorize_start(db, task_id, org, execution_id, session_id, token):
    """Record one runtime launch for an initial or reserved continuation turn."""
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('SELECT * FROM workflow_agent_sessions WHERE task_id=?', (task_id,)).fetchone()
        source_json = None
        if row:
            if not session_id or session_id != row['session_id'] or not token or not _resume_authority(connection, row):
                raise SessionConflict('Interactive turn lacks current session authority.')
            claim = current_session_claim(connection, row, token)
            if not claim or claim['kind'] != 'MESSAGE':
                raise SessionConflict('Interactive turn lacks its reserved input.')
        elif token or session_id:
            raise SessionConflict('Interactive initial turn lacks current execution authority.')
        else:
            source_json = json.dumps(initial_source(connection, db, execution_id, task_id))
        turn = row['turns'] if row else 0
        result = connection.execute("""INSERT INTO workflow_agent_turns(task_id,turn,organization_id,created_at,source_json)
            VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING""", (task_id, turn, org, int(time.time()), source_json)).rowcount
        if not result:
            raise SessionConflict('Interactive turn already has a runtime owner.')
        connection.commit()
        return turn


def _resume_authority(connection, row):
    return (row['state'] == 'RESUMING' and row['expires_at'] > int(time.time()) and _current(connection, row)
            and bool(current_session_claim(connection, row)))


def current_session_claim(connection, row, token=None):
    return connection.execute("""SELECT i.sequence,i.kind FROM workflow_agent_session_inputs i
        JOIN external_identity_links l ON l.organization_id=i.organization_id AND l.subject=i.sender_subject
            AND l.user_id=i.sender_id AND l.connector_id=? AND l.account=? AND l.provider=?
        WHERE i.session_owner_id=? AND i.sender_id=? AND i.state='CLAIMED' AND (? IS NULL OR i.claim_token=?)""",
        (row['connector_id'], row['account'], row['provider'], row['id'], row['initiator_id'], token, token)).fetchone()


def authorize_worker(db, task_id, execution_id, session_id, *, hosted=False):
    with db._get_connection() as connection:
        connection.execute('BEGIN')
        row = connection.execute('SELECT * FROM workflow_agent_sessions WHERE task_id=?', (task_id,)).fetchone()
        if row:
            if row['execution_id'] != execution_id or row['session_id'] != session_id or not _resume_authority(connection, row):
                raise SessionConflict('Interactive turn authority changed.')
        turn = row['turns'] if row else 0
        receipt = connection.execute("""SELECT source_json FROM workflow_agent_turns
            WHERE task_id=? AND turn=? AND finished_at IS NULL""", (task_id, turn)).fetchone()
        if not receipt:
            raise SessionConflict('Interactive turn has no active launch receipt.')
        if hosted:
            if (row and not is_hosted_session(session_id)) or (not row and session_id):
                raise SessionConflict('Interactive hosted turn requires its original native session.')
            initial = receipt if not row else connection.execute(
                'SELECT source_json FROM workflow_agent_turns WHERE task_id=? AND turn=0', (task_id,)).fetchone()
            source = initial_source(connection, db, execution_id, task_id,
                                    expected_status='WAITING_INPUT' if row else 'RUNNING')
            if not initial or not initial['source_json'] or json.loads(initial['source_json']) != source:
                raise SessionConflict('Interactive hosted conversation identity changed.')
            return turn, source
        if not row and (session_id or not receipt['source_json'] or
                        json.loads(receipt['source_json']) != initial_source(connection, db, execution_id, task_id)):
            raise SessionConflict('Interactive initial turn authority changed.')
        return turn


def hosted_launch_turn(db, task_id, execution_id, session_id):
    """Locate the reserved receipt for recording a proven undispatched failure."""
    with db._get_connection() as connection:
        rows = connection.execute("""SELECT DISTINCT r.turn FROM workflow_agent_turns r
            JOIN workflow_step_runs s ON s.task_run_id=r.task_id AND s.execution_id=?
            LEFT JOIN workflow_agent_sessions owner ON owner.task_id=r.task_id
            WHERE r.task_id=? AND r.finished_at IS NULL AND
            ((owner.id IS NULL AND r.turn=0 AND ? IS NULL AND r.source_json IS NOT NULL) OR
             (owner.execution_id=s.execution_id AND owner.turns=r.turn AND owner.session_id=?)) LIMIT 2""",
            (execution_id, task_id, session_id, session_id)).fetchall()
        if len(rows) != 1:
            raise SessionConflict('Interactive hosted launch has no unique reservation.')
        return rows[0]['turn']


def record_turn(db, task_id, turn):
    with db._get_connection() as connection:
        connection.execute('UPDATE workflow_agent_turns SET finished_at=? WHERE task_id=? AND turn=? AND finished_at IS NULL',
                           (int(time.time()), task_id, turn))
        connection.commit()


def _turn_finished(connection, task_id, turn):
    return bool(connection.execute('SELECT 1 FROM workflow_agent_turns WHERE task_id=? AND turn=? AND finished_at IS NOT NULL',
                                   (task_id, turn)).fetchone())


def turn_finished(db, task_id, turn):
    with db._get_connection() as connection:
        return _turn_finished(connection, task_id, turn)


def mark_pause_clean(db, execution_id):
    with db._get_connection() as connection:
        connection.execute("""UPDATE workflow_agent_session_checkpoints SET pause_clean=1 WHERE owner_id IN (
            SELECT id FROM workflow_agent_sessions WHERE execution_id=? AND state='WAITING')""", (execution_id,))
        connection.commit()


def next_session_jobs(db):
    with db._get_connection() as connection:
        now = int(time.time())
        return [dict(row) for row in connection.execute("""SELECT s.*,x.workflow_id,
                c.cost_usd+COALESCE(json_extract(c.checkpoint_json,'$.cost_usd'),0) AS cost_usd
            FROM workflow_agent_sessions s JOIN workflow_agent_session_checkpoints c ON c.owner_id=s.id
            JOIN workflow_executions x ON x.id=s.execution_id
            WHERE c.pause_clean=1 AND c.resumed=0 AND x.status='WAITING_INPUT' AND (
                s.state IN ('CLOSED','DONE_REQUESTED','REVOKED','EXPIRED') OR
                (s.state='WAITING' AND (s.expires_at<=? OR EXISTS (SELECT 1 FROM workflow_agent_session_inputs i
                    WHERE i.session_owner_id=s.id AND i.state='QUEUED'))) OR
                (s.state='RESUMING' AND (EXISTS (SELECT 1 FROM workflow_agent_turns r
                    WHERE r.task_id=s.task_id AND r.turn=s.turns AND r.finished_at IS NOT NULL)
                    OR (s.expires_at<=? AND NOT EXISTS (SELECT 1 FROM workflow_agent_turns r
                        WHERE r.task_id=s.task_id AND r.turn=s.turns)))))
            ORDER BY s.expires_at,s.id LIMIT 40""", (now, now))]


def claim_checkpoint(db, identifier, workflow, output_sanitizer=None):
    """Restore only a closed input stream and its frozen DAG predecessor state."""
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute("""SELECT s.*,c.checkpoint_json,c.input_tokens,c.output_tokens,c.cost_usd,t.result
            FROM workflow_agent_sessions s JOIN workflow_agent_session_checkpoints c ON c.owner_id=s.id
            JOIN task_runs t ON t.run_id=s.task_id JOIN workflow_executions x ON x.id=s.execution_id
            WHERE s.id=? AND x.workflow_id=? AND s.workflow_revision=? AND s.state='CLOSED'
              AND c.pause_clean=1 AND c.resumed=0 AND t.status='completed'""",
            (identifier, workflow.id, workflow.revision)).fetchone()
        if not row or not _current(connection, row) or not _turn_finished(connection, row['task_id'], row['turns']):
            return None
        done = connection.execute("""SELECT 1 FROM workflow_agent_session_inputs i
            JOIN external_identity_links l ON l.organization_id=i.organization_id AND l.subject=i.sender_subject
                AND l.user_id=i.sender_id AND l.connector_id=? AND l.account=? AND l.provider=?
            WHERE i.session_owner_id=? AND i.sender_id=? AND i.kind='DONE' AND i.state='CONSUMED'""",
            (row['connector_id'], row['account'], row['provider'], identifier, row['initiator_id'])).fetchone()
        if not done:
            raise SessionConflict('The initiator’s provider identity changed before DAG continuation.')
        checkpoint = json.loads(row['checkpoint_json'])
        from .hosted_budget import execution_settled_on_connection
        from .departments import budget_on_connection
        unbooked = max(0, checkpoint['cost_usd'] + row['cost_usd'] -
                       execution_settled_on_connection(connection, row['execution_id']))
        if not budget_on_connection(connection, row['department_id'], unbooked).get('allowed'):
            raise SessionConflict('Department budget does not permit interactive workflow continuation.')
        result = row['result'] or ''
        if output_sanitizer:
            result = output_sanitizer(row['step_key'], result)
        checkpoint['outputs'][row['step_key']] = result
        for key in ('input_tokens', 'output_tokens', 'cost_usd'):
            checkpoint[key] += row[key]
        connection.execute('UPDATE workflow_agent_session_checkpoints SET resumed=1 WHERE owner_id=?', (identifier,))
        connection.execute("""UPDATE workflow_step_runs SET status='COMPLETED',output_data=?,
            input_tokens=?,output_tokens=?,cost_usd=?,completed_at=? WHERE task_run_id=?""",
            (result, row['input_tokens'], row['output_tokens'], row['cost_usd'],
             datetime.now(timezone.utc).isoformat(), row['task_id']))
        connection.execute("UPDATE workflow_executions SET status='RUNNING' WHERE id=?", (row['execution_id'],))
        connection.commit()
        return {**checkpoint, 'execution_id': row['execution_id'],
                'user_context': {'sub': row['initiator_id'], 'org_id': row['organization_id']}}


def reserved_input(db, identifier):
    with db._get_connection() as connection:
        row = connection.execute("""SELECT sequence,kind,claim_token FROM workflow_agent_session_inputs
            WHERE session_owner_id=? AND state='CLAIMED'""", (identifier,)).fetchone()
        return dict(row) if row else None


def _close_wait(connection, row, status, reason):
    if not row or not row['pause_clean'] or row['resumed'] or not _quiet(connection, row['task_id']):
        return False
    timestamp = datetime.now(timezone.utc).isoformat()
    changed = connection.execute("""UPDATE workflow_executions SET status=?,completed_at=?,error_message=?
        WHERE id=? AND status='WAITING_INPUT'""", (status, timestamp, reason, row['execution_id'])).rowcount
    if not changed:
        return False
    connection.execute("""UPDATE workflow_step_runs SET status=?,completed_at=?,error_message=?
        WHERE task_run_id=? AND status='WAITING_INPUT'""", (status, timestamp, reason, row['task_id']))
    connection.execute("""UPDATE task_runs SET status=?,ended_at=?,error=?
        WHERE run_id=? AND status IN ('queued','waiting_input')""", (status.lower(), timestamp, reason, row['task_id']))
    _close_inputs(connection, row['id'], 'EXPIRED' if row['expires_at'] <= int(time.time()) else 'REVOKED')
    from .workflow_resource_locks import _release_terminal
    _release_terminal(connection, row['execution_id'])
    return True


def _quiet(connection, task_id):
    return not connection.execute('SELECT 1 FROM workflow_agent_turns WHERE task_id=? AND finished_at IS NULL',
                                  (task_id,)).fetchone()


def cancellable_session(connection, execution_id):
    row = connection.execute("""SELECT s.*,c.pause_clean,c.resumed FROM workflow_agent_sessions s
        JOIN workflow_agent_session_checkpoints c ON c.owner_id=s.id WHERE s.execution_id=? AND c.resumed=0""",
        (execution_id,)).fetchone()
    return row if row and row['pause_clean'] and _quiet(connection, row['task_id']) else None


def cancel_wait(connection, execution_id):
    return _close_wait(connection, cancellable_session(connection, execution_id), 'CANCELLED', 'Interactive session cancelled.')


def fail_wait(db, identifier, reason):
    """Fail a waiting run only when no unconfirmed turn may still be active."""
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute("""SELECT s.*,c.pause_clean,c.resumed FROM workflow_agent_sessions s
            JOIN workflow_agent_session_checkpoints c ON c.owner_id=s.id WHERE s.id=?""", (identifier,)).fetchone()
        result = _close_wait(connection, row, 'FAILED', reason)
        connection.commit()
        return result

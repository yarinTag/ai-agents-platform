"""SQLite draft publication journal. A committed UNKNOWN is never permission to resend."""
import base64
import hashlib
import json

from .agent_domains import get_domain

MAX_PATCH_BYTES = 4 * 1024 * 1024


def decode_patch(manifest, encoded):
    if (not isinstance(encoded,str) or len(encoded)>4*((MAX_PATCH_BYTES+2)//3)
            or manifest.get('patch_format')!='git-binary-v1'):
        raise ValueError('Invalid retained patch.')
    patch = base64.b64decode(encoded,validate=True)
    if (not 0<len(patch)<=MAX_PATCH_BYTES or type(manifest.get('patch_bytes')) is not int
            or manifest['patch_bytes']!=len(patch) or base64.b64encode(patch).decode()!=encoded
            or hashlib.sha256(patch).hexdigest()!=manifest.get('diff_sha256')):
        raise ValueError('Retained patch integrity mismatch.')
    return patch


def read_patch(conn, execution, task, key, operation):
    """Internal storage read. Callers must establish current repository access separately."""
    effect = evidence(conn,execution,task,key)
    if not effect or effect['operation_id']!=operation or not _exists(conn,'workspace_patches'):
        raise ValueError('Patch unavailable.')
    meta = effect['manifest']
    raw = json.dumps(meta,sort_keys=True,separators=(',',':'))
    if (hashlib.sha256(raw.encode()).hexdigest()!=operation or meta.get('task_id')!=task
            or meta.get('execution_id')!=execution or meta.get('step_key')!=key):
        raise ValueError('Patch scope mismatch.')
    row = conn.execute('SELECT payload FROM workspace_patches WHERE operation_id=?',(operation,)).fetchone()
    if not row:
        raise ValueError('Patch unavailable.')
    return decode_patch(meta,row['payload'])


def _exists(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def _authority(conn, task, execution, key, agent, domain):
    row = conn.execute("""SELECT s.id, w.organization_id, x.department_id FROM workflow_step_runs s
        JOIN workflow_executions x ON x.id=s.execution_id AND x.status='RUNNING'
        JOIN workflows w ON w.id=x.workflow_id AND w.department_id=x.department_id
        JOIN task_runs t ON t.run_id=s.task_run_id AND t.agent_id=s.agent_id
            AND t.organization_id=w.organization_id AND upper(t.status)='COMPLETED'
        WHERE s.task_run_id=? AND s.execution_id=? AND s.step_key=? AND s.agent_id=? AND s.status='RUNNING'
        """, (task, execution, key, agent)).fetchone()
    if not row:
        raise ValueError('Publication attempt is no longer active.')
    binding = None
    if _exists(conn, 'workflow_domain_attempts'):
        binding = conn.execute("SELECT * FROM workflow_domain_attempts WHERE task_id=?", (task,)).fetchone()
    if not binding and domain is None:
        return None
    if (not binding or binding['domain_id'] != domain or binding['step_run_id'] != row['id']
            or binding['execution_id'] != execution or binding['state'] != 'CLAIMED'):
        raise ValueError('Missing publication domain authority.')
    current = get_domain(conn, org_id=row['organization_id'], dept_id=row['department_id'], domain_id=domain)
    if (current['status'] != 'ACTIVE' or current['agent_id'] != agent or not current['writer_active']
            or current['quarantined_versions'] or current['active_writer_attempt_id'] != task
            or current['writer_epoch'] != binding['epoch'] or current['head_version'] != binding['base_version']):
        raise ValueError('Publication writer is no longer current.')
    return binding['epoch']


def start_push(db, workspace, step, branch, commit, diff_sha256, *, patch):
    task, execution = workspace['task_id'], workspace['execution_id']
    domain = step.params.get('agent_domain_id')
    manifest = {k: workspace[k] for k in ('connector_id', 'repository', 'base_branch', 'commit')}
    manifest.update(task_id=task, branch=branch, head=commit, diff_sha256=diff_sha256, domain_id=domain)
    if type(patch) is not bytes or not 0<len(patch)<=MAX_PATCH_BYTES or hashlib.sha256(patch).hexdigest()!=diff_sha256:
        raise ValueError('Exact bounded publication patch required.')
    manifest.update(patch_format='git-binary-v1',patch_bytes=len(patch),execution_id=execution,step_key=step.key)
    if workspace.get('provider')=='gitlab':
        manifest.update(provider='gitlab',project_id=workspace['project_id'],source_sha256=workspace['source_sha256'])
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        epoch = _authority(conn, task, execution, step.key, step.agent_id, domain)
        manifest['epoch'] = epoch
        raw = json.dumps(manifest, sort_keys=True, separators=(',', ':'))
        operation = hashlib.sha256(raw.encode()).hexdigest()
        conn.execute("""CREATE TABLE IF NOT EXISTS workspace_effects (
            operation_id TEXT PRIMARY KEY, execution_id TEXT NOT NULL, step_key TEXT NOT NULL,
            task_id TEXT UNIQUE NOT NULL, manifest TEXT NOT NULL, push TEXT NOT NULL,
            draft TEXT NOT NULL, receipt TEXT, UNIQUE(execution_id,step_key))""")
        if not conn.execute("""INSERT OR IGNORE INTO workspace_effects VALUES
                (?,?,?,?,?,'UNKNOWN','NOT_SENT',NULL)""", (operation, execution, step.key, task, raw)).rowcount:
            raise ValueError('Publication already reserved. Reconcile the original effect.')
        conn.execute("""CREATE TABLE IF NOT EXISTS workspace_patches (
            operation_id TEXT PRIMARY KEY REFERENCES workspace_effects(operation_id),payload TEXT NOT NULL)""")
        conn.execute('INSERT INTO workspace_patches VALUES (?,?)',(operation,base64.b64encode(patch).decode()))
        read_patch(conn,execution,task,step.key,operation)
        conn.commit()
    return operation


def _advance(db, operation, action, *, step=None, receipt=None):
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT * FROM workspace_effects WHERE operation_id=?', (operation,)).fetchone()
        if not row:
            raise ValueError('Unknown publication operation.')
        before = (row['push'], row['draft'])
        if action == 'pushed' and before == ('UNKNOWN', 'NOT_SENT'):
            conn.execute("UPDATE workspace_effects SET push='CONFIRMED' WHERE operation_id=?", (operation,))
        elif action == 'send' and before == ('CONFIRMED', 'NOT_SENT'):
            manifest = json.loads(row['manifest'])
            read_patch(conn,row['execution_id'],row['task_id'],row['step_key'],operation)
            epoch = _authority(conn, row['task_id'], row['execution_id'], step.key, step.agent_id,
                               step.params.get('agent_domain_id'))
            if epoch != manifest['epoch'] or step.key != row['step_key']:
                raise ValueError('Publication epoch changed.')
            conn.execute("UPDATE workspace_effects SET draft='UNKNOWN' WHERE operation_id=?", (operation,))
        elif action == 'created' and before == ('CONFIRMED', 'UNKNOWN'):
            conn.execute("UPDATE workspace_effects SET draft='CONFIRMED', receipt=? WHERE operation_id=?",
                         (json.dumps(receipt), operation))
        else:
            raise ValueError('Publication must be reconciled before continuing.')
        conn.commit()


def confirm_push(db, operation):
    _advance(db, operation, 'pushed')


def start_draft(db, operation, step):
    _advance(db, operation, 'send', step=step)


def confirm_draft(db, operation, response):
    from integrations.github_pr_evidence import publication_pin
    with db._get_connection() as conn:
        row = conn.execute('SELECT manifest FROM workspace_effects WHERE operation_id=?', (operation,)).fetchone()
    if not row:
        raise ValueError('Unknown publication operation.')
    meta = json.loads(row['manifest'])
    if meta.get('provider')=='gitlab':
        from integrations.gitlab_drafts import pin as gitlab_pin
        verified = gitlab_pin(response,meta)
        _advance(db,operation,'created',receipt=verified)
        return verified
    pin = publication_pin(response, meta['repository'], meta['branch'], meta['head'], meta['base_branch'])
    if not pin or response.get('state') != 'open' or pin['base']['sha'] != meta['commit']:
        raise ValueError('Unverified draft response. Reconcile the original publication.')
    _advance(db, operation, 'created', receipt=pin)
    return pin


def evidence(conn, execution, task, key):
    if not task or not _exists(conn, 'workspace_effects'):
        return None
    row = conn.execute("""SELECT * FROM workspace_effects WHERE execution_id=? AND task_id=? AND step_key=?""",
                       (execution, task, key)).fetchone()
    if not row:
        return None
    # The push uses an empty lease, so creation and push are the same remote effect.
    return dict(operation_id=row['operation_id'], branch_creation=row['push'], push=row['push'],
                draft=row['draft'], receipt=json.loads(row['receipt']) if row['receipt'] else None,
                manifest=json.loads(row['manifest']))


def require_confirmed_draft(db, execution, task, key, result):
    """A URL or model result alone cannot satisfy a required draft outcome."""
    with db._get_connection() as conn:
        conn.execute('BEGIN')
        effect = evidence(conn,execution,task,key)
        if (not effect or effect['push']!='CONFIRMED' or effect['draft']!='CONFIRMED'
                or not result.get('changed') or not result.get('pull_request_url')
                or effect['operation_id']!=result.get('operation_id')
                or not effect['receipt'] or effect['receipt']!=result.get('pull_request')
                or effect['receipt'].get('draft') is not True
                or effect['receipt']['number']!=result.get('pull_request_number')
                or effect['manifest']['head']!=result.get('commit')
                or effect['manifest']['branch']!=result.get('branch')
                or effect['manifest'].get('provider','github')!=result.get('provider','github')):
            raise RuntimeError('A confirmed draft receipt for this exact workflow step is required.')
        pin,meta = effect['receipt'],effect['manifest']
        url = result['pull_request_url']
        if meta.get('provider')=='gitlab':
            valid = (isinstance(url,str) and hashlib.sha256(url.encode()).hexdigest()==pin.get('url_sha256')
                     and pin.get('project_id')==meta['project_id'])
        else:
            valid = url==f"https://github.com/{meta['repository']}/pull/{pin['number']}"
        if (not valid or pin.get('head')!=dict(ref=meta['branch'],sha=meta['head'])
                or pin.get('base')!=dict(ref=meta['base_branch'],sha=meta['commit'])):
            raise RuntimeError('Draft receipt does not match the publication manifest.')
        read_patch(conn,execution,task,key,effect['operation_id'])

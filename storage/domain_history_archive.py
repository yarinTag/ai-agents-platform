"""Reviewed archive-only companion to the workflow-history v5 cutover."""
import hashlib
import json
import re

from .agent_domains import _canonical
from .configuration_snapshot import MigrationConflict, canonical, digest

ORDER = {
    'agent_domains': 'domain_id',
    'agent_domain_versions': 'domain_id,version',
    'agent_domain_quarantine': 'domain_id,version',
    'workflow_domain_attempts': 'step_run_id',
    'workspace_effects': 'operation_id',
    'workspace_patches': 'operation_id',
    'mcp_tool_schema_approvals': 'organization_id,connector_id,tool_name',
}


def _require(ok, reason):
    if not ok:
        raise MigrationConflict('Agent domain archive: ' + reason)


def _read(conn):
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    result = {}
    available = 100000
    size = 0
    for name, order in ORDER.items():
        rows = result[name] = []
        if name not in tables:
            continue
        for row in conn.execute(f'SELECT * FROM {name} ORDER BY {order}'):
            item = dict(row)
            available -= 1
            size += len(canonical(item).encode())
            _require(available >= 0 and size <= 32 * 1024 ** 2, 'inventory exceeds limit')
            rows.append(item)
    return result


def capture(conn, org):
    rows = _read(conn)
    domains = {}
    versions = {}
    promoted_outputs = set()
    heads = {}
    for d in rows['agent_domains']:
        key = d['domain_id']
        _require(key and key not in domains and d['organization_id'] == org and
                 conn.execute("""SELECT 1 FROM agents a JOIN departments b
                      ON b.id=a.department_id AND b.organization_id=a.organization_id
                      WHERE a.organization_id=? AND a.department_id=? AND a.id=?""",
                      (org, d['department_id'], d['agent_id'])).fetchone(), 'foreign agent or department')
        if d['project_id'] is not None:
            _require(conn.execute('SELECT 1 FROM projects WHERE organization_id=? AND id=?',
                                  (org, d['project_id'])).fetchone(), 'foreign project')
        _require(d['active_writer_attempt_id'] is None and d['lease_expires_at'] is None,
                 'unsettled writer')
        _require(type(d['writer_epoch']) is int and d['writer_epoch'] >= 0, 'invalid writer epoch')
        domains[key] = d
        heads[key] = (0, 0)

    for table in ('agent_domain_versions', 'agent_domain_quarantine'):
        for item in rows[table]:
            key, number = item['domain_id'], item['version']
            _require(key in domains and item['organization_id'] == org and
                     item['department_id'] == domains[key]['department_id'], 'foreign version')
            if table == 'agent_domain_quarantine':
                _require((key, number) in versions, 'orphan quarantine')
                continue
            base, epoch = heads[key]
            _require(number == base + 1 and item['base_version'] == base and
                     type(item['attempt_epoch']) is int and epoch < item['attempt_epoch']
                     <= domains[key]['writer_epoch'], 'broken version chain')
            raw = item['manifest_json']
            try:
                entries = json.loads(raw)
                valid = (isinstance(entries, list) and entries and _canonical(entries) == raw and
                         hashlib.sha256(raw.encode()).hexdigest() == item['manifest_sha256'] and
                         all(isinstance(e, dict) and isinstance(e.get('artifact_id'), str)
                             and e['artifact_id'] and isinstance(e.get('sha256'), str)
                             and re.fullmatch('[a-f0-9]{64}', e['sha256']) for e in entries))
            except (TypeError, ValueError, RecursionError):
                valid = False
            _require(valid, 'invalid manifest')
            if any(e.get('kind') == 'workflow_step_output' for e in entries):
                promoted_outputs.add((key, number))
            versions[key, number] = item
            heads[key] = (number, item['attempt_epoch'])
    for key, d in domains.items():
        _require(heads[key][0] == d['head_version'], 'head differs from history')

    for a in rows['workflow_domain_attempts']:
        key = a['domain_id']
        _require(key in domains and a['state'] in ('PROMOTED', 'RELEASED', 'BLOCKED',
                 'PUBLISHED_PROMOTION_BLOCKED'), 'unsettled workflow attempt')
        d = domains[key]
        step = conn.execute("""SELECT s.output_data,s.status FROM workflow_step_runs s
            JOIN workflow_executions x ON x.id=s.execution_id
            JOIN workflows w ON w.id=x.workflow_id AND w.department_id=x.department_id
            JOIN task_runs t ON t.run_id=s.task_run_id AND t.agent_id=s.agent_id
            WHERE s.id=? AND s.execution_id=? AND s.task_run_id=? AND s.agent_id=?
            AND w.organization_id=? AND t.organization_id=? AND x.department_id=?""",
            (a['step_run_id'], a['execution_id'], a['task_id'], d['agent_id'], org, org,
             d['department_id'])).fetchone()
        _require(step and 0 < a['epoch'] <= d['writer_epoch'] and
                 0 <= a['base_version'] <= d['head_version'], 'invalid step binding')
        if a['state'] != 'PROMOTED':
            _require(a['promoted_version'] is None, 'unexpected promotion')
            continue
        version = versions.get((key, a['promoted_version']))
        _require(version and version['attempt_id'] == a['task_id'] and
                 version['attempt_epoch'] == a['epoch'] and version['base_version'] == a['base_version']
                 and step['status'] == 'COMPLETED' and isinstance(step['output_data'], str)
                 and json.loads(version['manifest_json']) == [{
                     'artifact_id': a['step_run_id'], 'kind': 'workflow_step_output',
                     'sha256': hashlib.sha256(step['output_data'].encode()).hexdigest()
                 }], 'promotion differs from workflow evidence')
        promoted_outputs.discard((key, a['promoted_version']))
    _require(not promoted_outputs, 'missing workflow promotion receipt')
    _validate_journals(conn, org, rows)
    return rows


def _object(raw):
    try:
        value = json.loads(raw)
        if isinstance(value, dict):
            return value
    except (ValueError, TypeError, RecursionError):
        pass
    raise MigrationConflict('Invalid archived journal object.')


def _validate_journals(conn, org, rows):
    def connector(identifier):
        return isinstance(identifier, str) and conn.execute(
            'SELECT 1 FROM mcp_connectors WHERE id=? AND organization_id=?', (identifier, org)).fetchone()

    for approval in rows['mcp_tool_schema_approvals']:
        _require(approval['organization_id'] == org and connector(approval['connector_id']),
                 'foreign schema approval')
        raw = approval['latest_schema_json']
        _require(_canonical(_object(raw)) == raw and
                 hashlib.sha256(raw.encode()).hexdigest() == approval['latest_observed_sha256'],
                 'schema hash mismatch')
        if approval['status'] == 'APPROVED':
            _require(approval['approved_schema_sha256'] == approval['latest_observed_sha256']
                     and approval['approved_by'] and approval['approved_at'], 'invalid schema approval')

    attempts = {a['task_id']: a for a in rows['workflow_domain_attempts']}
    patches = {p['operation_id']:p['payload'] for p in rows['workspace_patches']}
    _require(len(patches)==len(rows['workspace_patches']),'duplicate publication patch')
    for effect in rows['workspace_effects']:
        _require(effect['push'] == 'CONFIRMED' and effect['draft'] in ('CONFIRMED', 'NOT_SENT'),
                 'publication requires reconciliation')
        raw = effect['manifest']
        meta = _object(raw)
        fields = {'task_id', 'branch', 'head', 'base_branch', 'commit', 'repository',
                  'connector_id', 'diff_sha256', 'domain_id', 'epoch'}
        if meta.get('provider')=='gitlab':
            fields.update(('provider','project_id','source_sha256'))
            _require(type(meta.get('project_id')) is int and 0<meta['project_id']<2**63
                     and re.fullmatch('[0-9a-f]{64}',str(meta.get('source_sha256')))
                     and 'patch_format' in meta and conn.execute("""SELECT 1 FROM mcp_connectors
                     WHERE organization_id=? AND id=? AND lower(provider)='gitlab'""",
                     (org,meta.get('connector_id'))).fetchone(),'invalid GitLab publication scope')
        if 'patch_format' in meta:
            from .workspace_effects import decode_patch
            fields.update(('patch_format','patch_bytes','execution_id','step_key'))
            _require(meta.get('execution_id')==effect['execution_id'] and meta.get('step_key')==effect['step_key'],
                     'publication patch scope mismatch')
            try:
                decode_patch(meta,patches.pop(effect['operation_id'],None))
            except ValueError:
                raise MigrationConflict('Invalid retained publication patch.') from None
        _require(set(meta) == fields and
                 _canonical(meta) == raw and hashlib.sha256(raw.encode()).hexdigest() == effect['operation_id']
                 and meta['task_id'] == effect['task_id'] and connector(meta['connector_id']),
                 'invalid publication manifest')
        step = conn.execute("""SELECT s.id FROM workflow_step_runs s
            JOIN workflow_executions x ON x.id=s.execution_id
            JOIN workflows w ON w.id=x.workflow_id AND w.department_id=x.department_id
            JOIN task_runs t ON t.run_id=s.task_run_id AND t.agent_id=s.agent_id
            WHERE s.task_run_id=? AND s.execution_id=? AND s.step_key=?
            AND w.organization_id=? AND t.organization_id=? AND s.status IN ('COMPLETED','FAILED','CANCELLED')""",
            (effect['task_id'], effect['execution_id'], effect['step_key'], org, org)).fetchall()
        _require(len(step) == 1, 'invalid publication step')
        attempt = attempts.get(effect['task_id'])
        if attempt:
            _require(attempt['step_run_id'] == step[0]['id'] and attempt['epoch'] == meta['epoch']
                     and attempt['domain_id'] == meta['domain_id'], 'invalid publication writer')
        else:
            _require(meta['domain_id'] is None and meta['epoch'] is None, 'missing publication writer')
        if effect['draft'] == 'NOT_SENT':
            _require(effect['receipt'] is None, 'unexpected draft receipt')
            continue
        pin = _object(effect['receipt'])
        if meta.get('provider')=='gitlab':
            _require(pin.get('provider')=='gitlab' and pin.get('project_id')==meta['project_id']
                     and re.fullmatch('[0-9a-f]{64}',str(pin.get('url_sha256'))),
                     'GitLab publication receipt mismatch')
        _require(type(pin.get('number')) is int and 0 < pin['number'] < 2**53 and pin.get('draft') is True
                 and pin.get('head') == {'sha': meta['head'], 'ref': meta['branch']}
                 and pin.get('base') == {'sha': meta['commit'], 'ref': meta['base_branch']},
                 'draft receipt mismatch')
    _require(not patches,'orphan publication patch')


def preview(source, org):
    from .sqlite_cutover_fence import source_connection
    with source_connection(source) as (conn, _, _):
        rows = capture(conn, org)
        return {'sha256': digest(rows), 'counts': {k: len(v) for k, v in rows.items()}}


def guard_inventory(conn, *, install=False):
    existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    statements = {}
    for table in ORDER.keys() & existing:
        for action in ('INSERT', 'UPDATE', 'DELETE'):
            name = 'domain_freeze_' + table + '_' + action.lower()
            statements[name] = (f'CREATE TRIGGER {name} BEFORE {action} ON {table} '
                "WHEN EXISTS(SELECT 1 FROM platform_authority_fence WHERE id=1 AND state='FROZEN') "
                "BEGIN SELECT RAISE(ABORT,'SOURCE_AUTHORITY_FROZEN'); END")
    actual = dict(conn.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' "
                               "AND name GLOB 'domain_freeze_*'"))
    if install:
        for name, sql in statements.items():
            if name not in actual:
                conn.execute(sql)
        return guard_inventory(conn)
    _require(actual == statements, 'freeze guards changed')
    return digest(statements)


def archive(cursor, org, cutover, rows):
    cursor.execute("""CREATE TABLE installation_domain_archive (
        organization_id TEXT NOT NULL, cutover_id TEXT NOT NULL, payload TEXT NOT NULL,
        sha256 TEXT NOT NULL, hold TEXT NOT NULL CHECK(hold='ARCHIVE_ONLY'),
        PRIMARY KEY(organization_id,cutover_id))""")
    cursor.execute('ALTER TABLE installation_domain_archive ENABLE ROW LEVEL SECURITY')
    cursor.execute('ALTER TABLE installation_domain_archive FORCE ROW LEVEL SECURITY')
    cursor.execute("""CREATE POLICY domain_archive_scope ON installation_domain_archive
        FOR SELECT USING (organization_id=NULLIF(current_setting('app.current_org_id',true),''))""")
    cursor.execute("""CREATE POLICY domain_archive_create ON installation_domain_archive
        FOR INSERT WITH CHECK (organization_id=NULLIF(current_setting('app.current_org_id',true),''))""")
    cursor.execute("""INSERT INTO installation_domain_archive VALUES (%s,%s,%s,%s,'ARCHIVE_ONLY')""",
                   (org, cutover, canonical(rows), digest(rows)))
    verify_archive(cursor, org, cutover, digest(rows))


def verify_archive(cursor, org, cutover, expected):
    cursor.execute("""SELECT payload,sha256 FROM installation_domain_archive
        WHERE organization_id=%s AND cutover_id=%s AND hold='ARCHIVE_ONLY'""", (org, cutover))
    row = cursor.fetchone()
    _require(row and row['sha256'] == expected == hashlib.sha256(row['payload'].encode()).hexdigest(),
             'target receipt mismatch')

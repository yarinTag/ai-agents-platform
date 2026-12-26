"""Durable, conservative per-request reservations for hosted model requests.

Reservations never auto-expire: a crash after dispatch has an unknown paid outcome.
Usage is integer micro-USD, with pricing provenance kept per call.
"""
import json
import uuid
from datetime import datetime
from decimal import Decimal, ROUND_CEILING


def micros(value):
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError('Hosted pricing must be finite and non-negative.')
    return int((number * 1_000_000).to_integral_value(rounding=ROUND_CEILING))


def initialize(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS hosted_model_requests (
        id TEXT PRIMARY KEY, organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        execution_id TEXT NOT NULL, task_id TEXT NOT NULL, model TEXT NOT NULL,
        reserved_micros INTEGER NOT NULL CHECK(reserved_micros>=0),
        charged_micros INTEGER, state TEXT NOT NULL CHECK(state IN ('RESERVED','SETTLED','UNKNOWN')),
        pricing_json TEXT NOT NULL, usage_json TEXT, created_at TEXT NOT NULL,
        FOREIGN KEY(organization_id) REFERENCES organizations(id) ON DELETE CASCADE,
        FOREIGN KEY(department_id) REFERENCES departments(id) ON DELETE CASCADE)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_hosted_budget ON hosted_model_requests(department_id,created_at)')


def outstanding(conn, department_id, month):
    """Settled ledger cost not already included in workflow aggregate costs."""
    rows = conn.execute("""SELECT r.execution_id,
        SUM(COALESCE(r.charged_micros,0)) AS ledger,
        COALESCE(e.total_cost_usd,0) AS booked, e.created_at AS execution_created
        FROM hosted_model_requests r LEFT JOIN workflow_executions e ON e.id=r.execution_id
        WHERE r.department_id=? AND r.created_at LIKE ? GROUP BY r.execution_id""",
        (department_id, month)).fetchall()
    return unbooked_micros(rows, month)


def unbooked_micros(rows, month):
    """Count settled request costs that a workflow aggregate has not booked."""
    return sum(max(0, int(row['ledger']) - (micros(row['booked'])
        if str(row['execution_created'] or '').startswith(month[:-1]) else 0)) for row in rows)


def monthly_spend(conn, department_id, month):
    """Read aggregates and outstanding ledger charges on the caller's snapshot."""
    workflow = conn.execute("""SELECT COALESCE(SUM(total_cost_usd),0) AS total
        FROM workflow_executions WHERE department_id=? AND created_at LIKE ?""", (department_id, month)).fetchone()
    builder = conn.execute("""SELECT COALESCE(SUM(cost_usd),0) AS total
        FROM workflow_builder_jobs WHERE department_id=? AND created_at LIKE ? AND cost_source='API_KEY'""",
        (department_id, month)).fetchone()
    return float(workflow['total']) + float(builder['total']) + outstanding(conn, department_id, month) / 1_000_000


def reserved_total(conn, department_id, month):
    row = conn.execute("""SELECT COALESCE(SUM(reserved_micros),0) AS total
        FROM hosted_model_requests WHERE department_id=? AND created_at LIKE ?
        AND state IN ('RESERVED','UNKNOWN')""", (department_id, month)).fetchone()
    return int(row['total'])


def subtree_department_ids(conn, root_id):
    """Return root_id and all descendant department/group/team IDs (cycle-safe)."""
    seen = []
    stack = [root_id]
    visited = set()
    while stack and len(seen) < 256:
        current = stack.pop()
        if not current or current in visited:
            continue
        visited.add(current)
        seen.append(current)
        children = conn.execute('SELECT id FROM departments WHERE parent_department_id=?', (current,)).fetchall()
        for row in children:
            if row['id'] not in visited:
                stack.append(row['id'])
    return seen


def ancestor_chain(conn, department_id):
    """Return [self, parent, grandparent, ...] up to root Department (cycle-safe)."""
    chain = []
    visited = set()
    current = department_id
    while current and current not in visited and len(chain) < 16:
        visited.add(current)
        row = conn.execute(
            'SELECT id, name, organization_id, parent_department_id, unit_type, monthly_budget_usd, budget_action, alert_threshold_pct FROM departments WHERE id=?',
            (current,),
        ).fetchone()
        if not row:
            break
        chain.append(dict(row))
        current = row['parent_department_id']
    return chain


def subtree_monthly_spend(conn, root_id, month):
    """Sum monthly spend across root_id and all descendant groups/teams."""
    return sum(monthly_spend(conn, dept_id, month) for dept_id in subtree_department_ids(conn, root_id))


def subtree_reserved_total(conn, root_id, month):
    """Sum active/unknown micro-USD reservations across root_id and all descendants."""
    return sum(reserved_total(conn, dept_id, month) for dept_id in subtree_department_ids(conn, root_id))


def reserve(db, context, amount_usd, pricing):
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        return reserve_on_connection(conn, context, amount_usd, pricing)


def reserve_on_connection(conn, context, amount_usd, pricing):
    """Reserve on an existing immediate transaction after checking caller and ancestor budgets."""
    amount = micros(amount_usd)
    now = datetime.now().isoformat()
    identity = 'hosted_call_' + uuid.uuid4().hex
    chain = ancestor_chain(conn, context.department_id)
    if not chain or chain[0]['organization_id'] != context.organization_id:
        raise ValueError('Department budget context is invalid.')
    period = now[:7] + '%'
    for unit in chain:
        if unit['organization_id'] != context.organization_id:
            raise ValueError('Department budget hierarchy crosses organization boundary.')
        booked = micros(subtree_monthly_spend(conn, unit['id'], period))
        held = subtree_reserved_total(conn, unit['id'], period)
        limit = micros(unit['monthly_budget_usd'] if unit['monthly_budget_usd'] is not None else 100)
        if booked + held + amount >= limit:
            unit_label = (unit.get('unit_type') or 'DEPARTMENT').capitalize()
            raise ValueError(f"{unit_label} '{unit['name']}' budget cannot reserve another model request.")
    conn.execute('''INSERT INTO hosted_model_requests
        (id,organization_id,department_id,execution_id,task_id,model,reserved_micros,state,pricing_json,created_at)
        VALUES(?,?,?,?,?,?,?,'RESERVED',?,?)''', (identity, context.organization_id, context.department_id,
        context.execution_id, context.task_id, context.model, amount, json.dumps(pricing), now))
    return identity


def settle(db, identity, actual_usd=None, usage=None):
    """Unknown outcomes retain their entire reservation; settlement is repeat-safe."""
    charge = micros(actual_usd) if actual_usd is not None else None
    with db._get_connection() as conn:
        conn.execute('''UPDATE hosted_model_requests SET state=?,charged_micros=?,usage_json=?
            WHERE id=? AND state='RESERVED' ''', ('UNKNOWN' if charge is None else 'SETTLED', charge,
            json.dumps(usage) if usage is not None else None, identity))


def task_usage(db, task_id):
    with db._get_connection() as conn:
        rows = conn.execute('SELECT charged_micros,reserved_micros,usage_json,state FROM hosted_model_requests '
                            'WHERE task_id=?', (task_id,)).fetchall()
    usages = [json.loads(row['usage_json']) for row in rows if row['usage_json']]
    return {'input_tokens': sum(u.get('input_tokens', 0) + u.get('cache_read_input_tokens', 0)
            + u.get('cache_creation_input_tokens', 0) for u in usages),
        'output_tokens': sum(u.get('output_tokens', 0) for u in usages),
        'cost_usd': sum(row['charged_micros'] or 0 for row in rows) / 1_000_000,
        'reserved_usd': sum(row['reserved_micros'] for row in rows if row['charged_micros'] is None) / 1_000_000,
        'uncertain': any(row['state'] != 'SETTLED' for row in rows), 'calls': len(rows)}


def execution_settled(db, execution_id):
    """This execution's already-accounted hosted usage in the current budget period."""
    with db._get_connection() as conn:
        return execution_settled_on_connection(conn, execution_id)


def execution_settled_on_connection(conn, execution_id):
    row = conn.execute("""SELECT COALESCE(SUM(charged_micros),0) AS total FROM hosted_model_requests
        WHERE execution_id=? AND state='SETTLED' AND created_at LIKE ?""",
        (execution_id, datetime.now().strftime('%Y-%m') + '%')).fetchone()
    return int(row['total']) / 1_000_000

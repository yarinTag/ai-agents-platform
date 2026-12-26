"""PostgreSQL v5/v6 hierarchical budget validation and ancestor rollup helpers."""
from math import isfinite

from .configuration_snapshot import MigrationConflict
from .hosted_budget import micros, unbooked_micros

_DEFAULT_MONTHLY_BUDGET_USD = 100.0
_VALID_UNIT_TYPES = ('DEPARTMENT', 'GROUP', 'TEAM')
_EXPECTED_PARENT_TYPE = {'GROUP': 'DEPARTMENT', 'TEAM': 'GROUP'}
_BUDGET_EPSILON = 1e-6


def pg_ancestor_chain(cursor, org_id: str, department_id: str) -> list[dict]:
    """Return [self, parent, grandparent, ...] within org_id (cycle-safe, max depth 16)."""
    chain = []
    visited = set()
    current = department_id
    while current and current not in visited and len(chain) < 16:
        visited.add(current)
        cursor.execute(
            """SELECT id, name, organization_id, parent_department_id,
                      monthly_budget_usd, budget_action
               FROM departments WHERE organization_id = %s AND id = %s""",
            (org_id, current),
        )
        row = cursor.fetchone()
        if row is None:
            break
        unit = dict(row)
        chain.append(unit)
        current = unit.get('parent_department_id')
    return chain


def pg_subtree_ids(cursor, org_id: str, root_id: str) -> list[str]:
    """Return root_id and all descendant IDs within org_id (cycle-safe)."""
    seen = []
    visited = set()
    stack = [root_id]
    while stack and len(seen) < 256:
        current = stack.pop()
        if not current or current in visited:
            continue
        visited.add(current)
        seen.append(current)
        cursor.execute(
            'SELECT id FROM departments WHERE organization_id = %s AND parent_department_id = %s',
            (org_id, current),
        )
        for row in cursor.fetchall():
            cid = row['id']
            if cid not in visited:
                stack.append(cid)
    return seen


def pg_validate_child_budget(
    cursor,
    org_id: str,
    *,
    parent_department_id: str | None,
    unit_type: str,
    monthly_budget_usd: float,
    exclude_id: str | None = None,
) -> None:
    """Enforce DEPARTMENT -> GROUP -> TEAM hierarchy and SUM(children) <= parent budget in Postgres."""
    utype = (unit_type or 'DEPARTMENT').upper()
    if utype not in _VALID_UNIT_TYPES:
        raise ValueError(f"unit_type must be one of {', '.join(_VALID_UNIT_TYPES)}.")
    if monthly_budget_usd is None or not isfinite(monthly_budget_usd) or monthly_budget_usd < 0:
        raise ValueError('monthly_budget_usd must be a finite non-negative number.')
    if utype in _EXPECTED_PARENT_TYPE and not parent_department_id:
        raise ValueError(f"A {utype} must have a parent {_EXPECTED_PARENT_TYPE[utype]}.")
    if not parent_department_id:
        return
    cursor.execute(
        'SELECT id, name, monthly_budget_usd FROM departments WHERE organization_id = %s AND id = %s FOR UPDATE',
        (org_id, parent_department_id),
    )
    parent = cursor.fetchone()
    if parent is None:
        raise MigrationConflict('Parent unit not found in this organization.')
    parent_budget = _DEFAULT_MONTHLY_BUDGET_USD if parent['monthly_budget_usd'] is None else float(parent['monthly_budget_usd'])
    if exclude_id:
        cursor.execute(
            'SELECT COALESCE(SUM(monthly_budget_usd), 0) AS total FROM departments WHERE organization_id = %s AND parent_department_id = %s AND id != %s',
            (org_id, parent_department_id, exclude_id),
        )
    else:
        cursor.execute(
            'SELECT COALESCE(SUM(monthly_budget_usd), 0) AS total FROM departments WHERE organization_id = %s AND parent_department_id = %s',
            (org_id, parent_department_id),
        )
    allocated = float(cursor.fetchone()['total'])
    if allocated + float(monthly_budget_usd) > parent_budget + _BUDGET_EPSILON:
        available = max(0.0, parent_budget - allocated)
        raise ValueError(
            f"Child budget (${monthly_budget_usd:.2f}) exceeds remaining parent '{parent['name']}' budget (${available:.2f} available)."
        )


def pg_check_ancestor_budgets(cursor, org_id: str, department_id: str, req_micros: int, month_prefix: str, budget_error_cls) -> None:
    """Lock all ancestors in deterministic ID order and verify rolled-up subtree spend at every tier."""
    chain = pg_ancestor_chain(cursor, org_id, department_id)
    if not chain:
        raise MigrationConflict('Department not found.')

    # Acquire advisory locks in sorted unit ID order to prevent deadlocks across concurrent teams.
    for lock_id in sorted(u['id'] for u in chain):
        cursor.execute(
            """SELECT pg_advisory_xact_lock(
                   hashtextextended('dept-budget:' || current_schema() || ':' || %s || ':' || %s, 0)
               )""",
            (org_id, lock_id),
        )

    for unit in chain:
        uid = unit['id']
        raw_limit = unit['monthly_budget_usd']
        limit_usd = _DEFAULT_MONTHLY_BUDGET_USD if raw_limit is None else float(raw_limit)
        if limit_usd <= 0:
            if req_micros > 0:
                raise budget_error_cls(f"Unit '{unit['name']}' monthly budget does not allow positive spend.")
            limit_micros = 0
        else:
            limit_micros = micros(limit_usd)

        subtree = pg_subtree_ids(cursor, org_id, uid)
        booked_micros = 0
        held_micros = 0
        for member_id in subtree:
            cursor.execute(
                """SELECT COALESCE(SUM(total_cost_usd), 0) AS total
                   FROM workflow_executions
                   WHERE organization_id = %s AND department_id = %s AND created_at LIKE %s""",
                (org_id, member_id, month_prefix),
            )
            workflow_usd = float(cursor.fetchone()['total'])
            cursor.execute(
                """SELECT COALESCE(SUM(cost_usd), 0) AS total
                   FROM workflow_builder_jobs
                   WHERE organization_id = %s AND department_id = %s
                     AND created_at LIKE %s AND cost_source = 'API_KEY'""",
                (org_id, member_id, month_prefix),
            )
            builder_usd = float(cursor.fetchone()['total'])
            cursor.execute(
                """SELECT r.execution_id,
                          SUM(COALESCE(r.charged_micros, 0)) AS ledger,
                          COALESCE(e.total_cost_usd, 0) AS booked,
                          e.created_at AS execution_created
                   FROM hosted_model_requests r
                   LEFT JOIN workflow_executions e
                     ON e.organization_id = r.organization_id AND e.id = r.execution_id
                   WHERE r.organization_id = %s AND r.department_id = %s AND r.created_at LIKE %s
                   GROUP BY r.execution_id, e.total_cost_usd, e.created_at""",
                (org_id, member_id, month_prefix),
            )
            outstanding = unbooked_micros(cursor.fetchall(), month_prefix)
            booked_micros += micros(workflow_usd + builder_usd) + outstanding
            cursor.execute(
                """SELECT COALESCE(SUM(reserved_micros), 0) AS held
                   FROM hosted_model_requests
                   WHERE organization_id = %s AND department_id = %s
                     AND created_at LIKE %s AND state IN ('RESERVED', 'UNKNOWN')""",
                (org_id, member_id, month_prefix),
            )
            held_micros += int(cursor.fetchone()['held'])

        if booked_micros + held_micros + req_micros >= limit_micros:
            raise budget_error_cls(f"Unit '{unit['name']}' monthly budget exceeded.")

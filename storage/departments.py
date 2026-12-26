"""Departments, Groups & Teams persistence with hierarchical budget allocation and rollup."""
from datetime import datetime
from math import isfinite
from typing import Any, Dict, List, Optional
import uuid

from .hosted_budget import (
    ancestor_chain,
    subtree_monthly_spend,
    subtree_reserved_total,
)
from .records import Department

VALID_UNIT_TYPES = ('DEPARTMENT', 'GROUP', 'TEAM')
_EXPECTED_PARENT_TYPE = {
    'GROUP': 'DEPARTMENT',
    'TEAM': 'GROUP',
}
_BUDGET_EPSILON = 1e-6


def _validate_budget_value(value: float) -> float:
    if value is None or not isfinite(value) or value < 0:
        raise ValueError('monthly_budget_usd must be a finite non-negative number.')
    return float(value)


def _children_allocated_budget(conn, parent_id: str, exclude_id: Optional[str] = None) -> float:
    if exclude_id:
        row = conn.execute(
            'SELECT COALESCE(SUM(monthly_budget_usd), 0.0) AS total FROM departments WHERE parent_department_id=? AND id!=?',
            (parent_id, exclude_id),
        ).fetchone()
    else:
        row = conn.execute(
            'SELECT COALESCE(SUM(monthly_budget_usd), 0.0) AS total FROM departments WHERE parent_department_id=?',
            (parent_id,),
        ).fetchone()
    return float(row['total']) if row else 0.0


def _validate_parent_and_budget(
    conn,
    *,
    organization_id: Optional[str],
    parent_department_id: Optional[str],
    unit_type: str,
    monthly_budget_usd: float,
    exclude_id: Optional[str] = None,
) -> None:
    if unit_type not in VALID_UNIT_TYPES:
        raise ValueError(f"unit_type must be one of {', '.join(VALID_UNIT_TYPES)}.")
    _validate_budget_value(monthly_budget_usd)

    if unit_type in _EXPECTED_PARENT_TYPE and not parent_department_id:
        expected = _EXPECTED_PARENT_TYPE[unit_type]
        raise ValueError(f"A {unit_type} must have a parent {expected}.")

    if not parent_department_id:
        return

    parent = conn.execute(
        'SELECT id, name, organization_id, unit_type, monthly_budget_usd FROM departments WHERE id=?',
        (parent_department_id,),
    ).fetchone()
    if not parent or parent['organization_id'] != organization_id:
        raise ValueError('The parent unit must belong to this organization.')

    parent_type = (parent['unit_type'] or 'DEPARTMENT').upper()
    if unit_type in _EXPECTED_PARENT_TYPE and parent_type != _EXPECTED_PARENT_TYPE[unit_type]:
        raise ValueError(
            f"A {unit_type} must belong to a {_EXPECTED_PARENT_TYPE[unit_type]} (got {parent_type})."
        )

    parent_budget = float(parent['monthly_budget_usd']) if parent['monthly_budget_usd'] is not None else 100.0
    already_allocated = _children_allocated_budget(conn, parent_department_id, exclude_id=exclude_id)
    if already_allocated + monthly_budget_usd > parent_budget + _BUDGET_EPSILON:
        available = max(0.0, parent_budget - already_allocated)
        raise ValueError(
            f"Child budget (${monthly_budget_usd:.2f}) exceeds remaining budget of {parent_type} "
            f"'{parent['name']}' (${available:.2f} available of ${parent_budget:.2f})."
        )


class DepartmentsRepository:
    def __init__(self, connection_factory):
        self._get_connection = connection_factory

    def create_department(
        self,
        id: Optional[str] = None,
        name: str = '',
        description: Optional[str] = None,
        monthly_budget_usd: float = 100.0,
        budget_action: str = 'HARD_STOP',
        alert_threshold_pct: float = 80.0,
        organization_id: Optional[str] = None,
        parent_department_id: Optional[str] = None,
        unit_type: str = 'DEPARTMENT',
    ) -> Department:
        """Create a DEPARTMENT, GROUP or TEAM with strict parent budget allocation."""
        normalized_type = (unit_type or 'DEPARTMENT').upper()
        if not id:
            prefix = 'team' if normalized_type == 'TEAM' else 'grp' if normalized_type == 'GROUP' else 'dept'
            id = f'{prefix}_{uuid.uuid4().hex[:10]}'
        now = datetime.now().isoformat()
        with self._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            _validate_parent_and_budget(
                conn,
                organization_id=organization_id,
                parent_department_id=parent_department_id,
                unit_type=normalized_type,
                monthly_budget_usd=monthly_budget_usd,
            )
            conn.execute(
                """INSERT INTO departments (
                    id, name, description, monthly_budget_usd, budget_action,
                    alert_threshold_pct, organization_id, created_at, updated_at,
                    parent_department_id, unit_type
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    id, name, description, monthly_budget_usd, budget_action,
                    alert_threshold_pct, organization_id, now, now,
                    parent_department_id, normalized_type,
                ),
            )
            conn.commit()
        return self.get_department(id)

    def get_department(self, id: str) -> Optional[Department]:
        """Fetch a department/group/team by ID with rolled-up spend and child allocation."""
        with self._get_connection() as conn:
            conn.execute('BEGIN')
            return department_on_connection(conn, id)

    def list_departments(self, organization_id: Optional[str] = None) -> List[Department]:
        """List all units, optionally filtered by organization_id."""
        with self._get_connection() as conn:
            conn.execute('BEGIN')
            if organization_id:
                rows = conn.execute(
                    'SELECT id FROM departments WHERE organization_id = ? ORDER BY name ASC',
                    (organization_id,),
                ).fetchall()
            else:
                rows = conn.execute('SELECT id FROM departments ORDER BY name ASC').fetchall()
            return [dept for r in rows if (dept := department_on_connection(conn, r['id']))]

    def update_department(self, id: str, **kwargs) -> Optional[Department]:
        """Update unit configuration while preserving parent ceiling and children floor."""
        fields = []
        params = []
        now = datetime.now().isoformat()
        with self._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            existing = conn.execute(
                'SELECT id, name, organization_id, parent_department_id, unit_type, monthly_budget_usd FROM departments WHERE id=?',
                (id,),
            ).fetchone()
            if not existing:
                return None

            if 'monthly_budget_usd' in kwargs and kwargs['monthly_budget_usd'] is not None:
                new_budget = _validate_budget_value(kwargs['monthly_budget_usd'])
                unit_type = (existing['unit_type'] or 'DEPARTMENT').upper()
                _validate_parent_and_budget(
                    conn,
                    organization_id=existing['organization_id'],
                    parent_department_id=existing['parent_department_id'],
                    unit_type=unit_type,
                    monthly_budget_usd=new_budget,
                    exclude_id=id,
                )
                children_allocated = _children_allocated_budget(conn, id)
                if new_budget + _BUDGET_EPSILON < children_allocated:
                    raise ValueError(
                        f"Cannot reduce {unit_type} '{existing['name']}' budget to ${new_budget:.2f}: "
                        f"${children_allocated:.2f} is already allocated to child units."
                    )

            for k in ('name', 'description', 'monthly_budget_usd', 'budget_action', 'alert_threshold_pct'):
                if k in kwargs and kwargs[k] is not None:
                    fields.append(f'{k} = ?')
                    params.append(kwargs[k])
            if fields:
                fields.append('updated_at = ?')
                params.append(now)
                params.append(id)
                conn.execute(f"UPDATE departments SET {', '.join(fields)} WHERE id = ?", params)
                conn.commit()
        return self.get_department(id)

    def get_department_monthly_spend(
        self, department_id: str, year: Optional[int] = None, month: Optional[int] = None
    ) -> float:
        """Calculate rolled-up monthly spend for a department, group, or team."""
        now = datetime.now()
        y = year or now.year
        m = month or now.month
        month_prefix = f'{y:04d}-{m:02d}%'
        with self._get_connection() as conn:
            conn.execute('BEGIN')
            return subtree_monthly_spend(conn, department_id, month_prefix)

    def check_department_budget(self, department_id: str, requested_cost: float = 0.0) -> Dict[str, Any]:
        """Check budget limits across the unit and its ancestor chain (TEAM -> GROUP -> DEPARTMENT)."""
        with self._get_connection() as conn:
            conn.execute('BEGIN')
            return budget_on_connection(conn, department_id, requested_cost)


def department_on_connection(conn, id: str) -> Optional[Department]:
    """Map a unit, its rolled-up spend, and its child budget allocation on the supplied transaction."""
    row = conn.execute('SELECT * FROM departments WHERE id = ?', (id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    monthly = float(d['monthly_budget_usd']) if d.get('monthly_budget_usd') is not None else 100.0
    allocated = _children_allocated_budget(conn, id)
    period = datetime.now().strftime('%Y-%m') + '%'
    return Department(
        id=d['id'],
        name=d['name'],
        description=d.get('description'),
        monthly_budget_usd=monthly,
        current_spend_usd=subtree_monthly_spend(conn, id, period),
        budget_action=d.get('budget_action') or 'HARD_STOP',
        alert_threshold_pct=float(d.get('alert_threshold_pct') or 80.0),
        organization_id=d.get('organization_id'),
        parent_department_id=d.get('parent_department_id'),
        unit_type=(d.get('unit_type') or 'DEPARTMENT').upper(),
        allocated_children_budget_usd=round(allocated, 4),
        remaining_unallocated_budget_usd=round(max(0.0, monthly - allocated), 4),
        created_at=d.get('created_at'),
        updated_at=d.get('updated_at'),
    )


def budget_on_connection(conn, department_id: str, requested_cost: float = 0.0) -> Dict[str, Any]:
    """Check unit budget and every ancestor budget (TEAM -> GROUP -> DEPARTMENT)."""
    chain = ancestor_chain(conn, department_id)
    if not chain:
        return {'allowed': True, 'reason': 'No department limit'}
    period = datetime.now().strftime('%Y-%m') + '%'
    own_spend = 0.0
    own_reserved = 0.0
    own_budget = 100.0
    is_alert = False

    for idx, unit in enumerate(chain):
        uid = unit['id']
        spend = subtree_monthly_spend(conn, uid, period)
        reserved = subtree_reserved_total(conn, uid, period) / 1_000_000
        budget = float(unit['monthly_budget_usd']) if unit['monthly_budget_usd'] is not None else 100.0
        unit_type = (unit.get('unit_type') or 'DEPARTMENT').upper()
        if idx == 0:
            own_spend, own_reserved, own_budget = spend, reserved, budget
        if (spend + reserved + requested_cost) >= budget:
            return {
                'allowed': False,
                'action': unit.get('budget_action') or 'HARD_STOP',
                'department_id': department_id,
                'blocking_department_id': uid,
                'blocking_unit_type': unit_type,
                'current_spend_usd': spend,
                'reserved_usd': reserved,
                'monthly_budget_usd': budget,
                'message': (
                    f"{unit_type.capitalize()} '{unit['name']}' exceeded monthly budget "
                    f"(${spend:.2f}/${budget:.2f}). Additional budget required."
                ),
            }
        if budget > 0 and (spend / budget) * 100.0 >= float(unit.get('alert_threshold_pct') or 80.0):
            is_alert = True

    return {
        'allowed': True,
        'department_id': department_id,
        'current_spend_usd': own_spend,
        'reserved_usd': own_reserved,
        'monthly_budget_usd': own_budget,
        'is_alert': is_alert,
    }

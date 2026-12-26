"""Departments persistence operations; dependencies are injected callbacks."""
from .records import Department
from .hosted_budget import monthly_spend, reserved_total
from datetime import datetime
from typing import Any, Dict, List, Optional
import uuid


class DepartmentsRepository:
    def __init__(self, connection_factory):
        self._get_connection = connection_factory

    def create_department(
        self,
        id: Optional[str] = None,
        name: str = "",
        description: Optional[str] = None,
        monthly_budget_usd: float = 100.0,
        budget_action: str = "HARD_STOP",
        alert_threshold_pct: float = 80.0,
        organization_id: Optional[str] = None,
        parent_department_id: Optional[str] = None,
    ) -> Department:
        """Create a new department."""
        if not id:
            id = f"dept_{uuid.uuid4().hex[:10]}"
        now = datetime.now().isoformat()
        with self._get_connection() as conn:
            if parent_department_id and not conn.execute(
                "SELECT 1 FROM departments WHERE id=? AND organization_id=?",
                (parent_department_id, organization_id),
            ).fetchone():
                raise ValueError("The parent department must belong to this organization.")
            conn.execute("""
                INSERT INTO departments (id, name, description, monthly_budget_usd, budget_action, alert_threshold_pct, organization_id, created_at, updated_at, parent_department_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (id, name, description, monthly_budget_usd, budget_action, alert_threshold_pct, organization_id, now, now, parent_department_id))
            conn.commit()
        return self.get_department(id)

    def get_department(self, id: str) -> Optional[Department]:
        """Fetch a department by ID."""
        with self._get_connection() as conn:
            conn.execute('BEGIN')
            return department_on_connection(conn, id)

    def list_departments(self, organization_id: Optional[str] = None) -> List[Department]:
        """List all departments, optionally filtered by organization_id."""
        with self._get_connection() as conn:
            if organization_id:
                rows = conn.execute(
                    "SELECT id FROM departments WHERE organization_id = ? ORDER BY name ASC",
                    (organization_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT id FROM departments ORDER BY name ASC").fetchall()
        return [self.get_department(r['id']) for r in rows if r['id']]

    def update_department(self, id: str, **kwargs) -> Optional[Department]:
        """Update department configuration."""
        fields = []
        params = []
        now = datetime.now().isoformat()
        for k in ("name", "description", "monthly_budget_usd", "budget_action", "alert_threshold_pct"):
            if k in kwargs and kwargs[k] is not None:
                fields.append(f"{k} = ?")
                params.append(kwargs[k])
        if fields:
            fields.append("updated_at = ?")
            params.append(now)
            params.append(id)
            with self._get_connection() as conn:
                conn.execute(f"UPDATE departments SET {', '.join(fields)} WHERE id = ?", params)
                conn.commit()
        return self.get_department(id)

    def get_department_monthly_spend(self, department_id: str, year: Optional[int] = None, month: Optional[int] = None) -> float:
        """
        Calculate actual monthly spend for a department.
        Per user decision: ONLY enforces and counts runs using API keys (cost_source='API_KEY').
        Subscription CLI runs are zero-billed against the budget.
        """
        now = datetime.now()
        y = year or now.year
        m = month or now.month
        month_prefix = f"{y:04d}-{m:02d}%"

        with self._get_connection() as conn:
            conn.execute('BEGIN')
            return monthly_spend(conn, department_id, month_prefix)

    def check_department_budget(self, department_id: str, requested_cost: float = 0.0) -> Dict[str, Any]:
        """
        Check department budget limits against monthly spend.
        Action: HARD_STOP (per user decision) when spend >= monthly_budget_usd.
        """
        with self._get_connection() as conn:
            conn.execute('BEGIN')
            return budget_on_connection(conn, department_id, requested_cost)


def department_on_connection(conn, id):
    """Map a department and its spend using the supplied transaction."""
    row = conn.execute("SELECT * FROM departments WHERE id = ?", (id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    return Department(
        id=d['id'],
        name=d['name'],
        description=d.get('description'),
        monthly_budget_usd=float(d['monthly_budget_usd']) if d.get('monthly_budget_usd') is not None else 100.0,
        current_spend_usd=monthly_spend(conn, id, datetime.now().strftime('%Y-%m') + '%'),
        budget_action=d.get('budget_action') or 'HARD_STOP',
        alert_threshold_pct=float(d.get('alert_threshold_pct') or 80.0),
        organization_id=d.get('organization_id'),
        parent_department_id=d.get('parent_department_id'),
        created_at=d.get('created_at'),
        updated_at=d.get('updated_at')
    )


def budget_on_connection(conn, department_id, requested_cost=0.0):
    row = conn.execute('SELECT name,monthly_budget_usd,budget_action,alert_threshold_pct FROM departments WHERE id=?',
                       (department_id,)).fetchone()
    if row is None:
        return {"allowed": True, "reason": "No department limit"}
    period = datetime.now().strftime('%Y-%m') + '%'
    current_spend = monthly_spend(conn, department_id, period)
    reserved = reserved_total(conn, department_id, period) / 1_000_000
    budget = float(row['monthly_budget_usd']) if row['monthly_budget_usd'] is not None else 100.0

    if (current_spend + reserved + requested_cost) >= budget:
        return {
            "allowed": False,
            "action": row['budget_action'] or 'HARD_STOP',
            "department_id": department_id,
            "current_spend_usd": current_spend,
            "reserved_usd": reserved,
            "monthly_budget_usd": budget,
            "message": f"Department '{row['name']}' exceeded monthly budget (${current_spend:.2f}/${budget:.2f}). Additional budget required."
        }

    is_alert = (current_spend / budget) * 100.0 >= float(row['alert_threshold_pct'] or 80.0) if budget > 0 else False
    return {
        "allowed": True,
        "department_id": department_id,
        "current_spend_usd": current_spend,
        "reserved_usd": reserved,
        "monthly_budget_usd": budget,
        "is_alert": is_alert
    }

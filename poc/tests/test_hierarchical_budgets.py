"""Tests for Organization -> Department -> Group -> Team hierarchical budget allocation and rollup."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.dependencies import get_db_manager
from backend.router_registry import register_routers
from backend.security import create_access_token
from persistence import DatabaseManager
from storage.hosted_budget import reserve


def _setup_db(tmp_path):
    db = DatabaseManager(str(tmp_path / 'hierarchy.db'))
    db.create_organization(id='org1', name='Org One', slug='org-one')
    db.create_user(id='admin1', organization_id='org1', email='admin@example.test', full_name='Admin', role='ORG_ADMIN')
    return db


def test_department_group_team_budget_pool_enforcement(tmp_path):
    db = _setup_db(tmp_path)
    dept = db.create_department(
        id='dept_eng', name='Engineering', monthly_budget_usd=500.0,
        organization_id='org1', unit_type='DEPARTMENT',
    )
    assert dept.unit_type == 'DEPARTMENT'
    assert dept.remaining_unallocated_budget_usd == 500.0

    # A TEAM cannot be created directly under a DEPARTMENT (must be under a GROUP).
    with pytest.raises(ValueError, match='TEAM must belong to a GROUP'):
        db.create_department(
            name='Orphan Team', monthly_budget_usd=50.0,
            organization_id='org1', parent_department_id=dept.id, unit_type='TEAM',
        )

    # A GROUP exceeding parent DEPARTMENT budget is rejected.
    with pytest.raises(ValueError, match='exceeds remaining budget'):
        db.create_department(
            name='Huge Group', monthly_budget_usd=600.0,
            organization_id='org1', parent_department_id=dept.id, unit_type='GROUP',
        )

    group = db.create_department(
        id='grp_platform', name='Platform Group', monthly_budget_usd=300.0,
        organization_id='org1', parent_department_id=dept.id, unit_type='GROUP',
    )
    assert db.get_department(dept.id).allocated_children_budget_usd == 300.0
    assert db.get_department(dept.id).remaining_unallocated_budget_usd == 200.0

    team_a = db.create_department(
        id='team_a', name='Team Alpha', monthly_budget_usd=180.0,
        organization_id='org1', parent_department_id=group.id, unit_type='TEAM',
    )
    team_b = db.create_department(
        id='team_b', name='Team Beta', monthly_budget_usd=120.0,
        organization_id='org1', parent_department_id=group.id, unit_type='TEAM',
    )
    assert team_a.unit_type == 'TEAM' and team_b.unit_type == 'TEAM'
    assert db.get_department(group.id).allocated_children_budget_usd == 300.0
    assert db.get_department(group.id).remaining_unallocated_budget_usd == 0.0

    # Team C cannot exceed the Group's remaining $0 budget.
    with pytest.raises(ValueError, match='exceeds remaining budget'):
        db.create_department(
            name='Team Gamma', monthly_budget_usd=10.0,
            organization_id='org1', parent_department_id=group.id, unit_type='TEAM',
        )

    # Cannot shrink Group budget below what is already allocated to Teams ($300).
    with pytest.raises(ValueError, match='already allocated to child units'):
        db.update_department(group.id, monthly_budget_usd=250.0)

    # Cannot increase Team A budget beyond Group's budget ceiling.
    with pytest.raises(ValueError, match='exceeds remaining budget'):
        db.update_department(team_a.id, monthly_budget_usd=200.0)


def test_hierarchical_hosted_budget_reservation_rollup(tmp_path):
    db = _setup_db(tmp_path)
    dept = db.create_department(id='d1', name='Dept', monthly_budget_usd=100.0, organization_id='org1', unit_type='DEPARTMENT')
    grp = db.create_department(id='g1', name='Group', monthly_budget_usd=60.0, organization_id='org1', parent_department_id=dept.id, unit_type='GROUP')
    t1 = db.create_department(id='t1', name='Team1', monthly_budget_usd=40.0, organization_id='org1', parent_department_id=grp.id, unit_type='TEAM')
    t2 = db.create_department(id='t2', name='Team2', monthly_budget_usd=20.0, organization_id='org1', parent_department_id=grp.id, unit_type='TEAM')

    ctx1 = SimpleNamespace(organization_id='org1', department_id=t1.id, execution_id='ex1', task_id='tk1', model='m1')
    reserve(db, ctx1, 35.0, {'model': 'm1'})

    # Exceeding Team1's own $40 budget fails even though Group has $25 left.
    with pytest.raises(ValueError, match="Team 'Team1' budget"):
        reserve(db, ctx1, 10.0, {'model': 'm1'})

    # Team2 can reserve $15 (within Team2 $20 and Group $60: 35 + 15 = 50).
    ctx2 = SimpleNamespace(organization_id='org1', department_id=t2.id, execution_id='ex2', task_id='tk2', model='m1')
    reserve(db, ctx2, 15.0, {'model': 'm1'})

    # check_department_budget for Team2 reflects ancestor rollup.
    check = db.check_department_budget(t2.id, requested_cost=10.0)
    assert check['allowed'] is False
    assert check['blocking_department_id'] == t2.id


def test_organizations_api_hierarchical_units(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_DEV_MODE', '1')
    db = _setup_db(tmp_path)
    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db
    token = create_access_token({'sub': 'admin1', 'org_id': 'org1', 'role': 'ORG_ADMIN'})

    with TestClient(app, headers={'Authorization': f'Bearer {token}'}) as client:
        d = client.post('/api/v1/departments', json={'name': 'R&D', 'monthly_budget_usd': 400.0, 'unit_type': 'DEPARTMENT'})
        assert d.status_code == 201, d.text
        dept_id = d.json()['id']

        g = client.post('/api/v1/departments', json={
            'name': 'Core AI', 'monthly_budget_usd': 200.0, 'unit_type': 'GROUP', 'parent_department_id': dept_id,
        })
        assert g.status_code == 201, g.text
        grp_id = g.json()['id']

        t_ok = client.post('/api/v1/departments', json={
            'name': 'Agents Team', 'monthly_budget_usd': 150.0, 'unit_type': 'TEAM', 'parent_department_id': grp_id,
        })
        assert t_ok.status_code == 201, t_ok.text

        t_over = client.post('/api/v1/departments', json={
            'name': 'Overflow Team', 'monthly_budget_usd': 60.0, 'unit_type': 'TEAM', 'parent_department_id': grp_id,
        })
        assert t_over.status_code == 422

        listed = client.get('/api/v1/departments').json()
        grp_view = next(item for item in listed if item['id'] == grp_id)
        assert grp_view['unit_type'] == 'GROUP'
        assert grp_view['allocated_children_budget_usd'] == 150.0
        assert grp_view['remaining_unallocated_budget_usd'] == 50.0

        # Valid inline PUT budget update within Group ceiling succeeds; exceeding ceiling fails 422.
        team_id = t_ok.json()['id']
        up_ok = client.put(f'/api/v1/departments/{team_id}', json={'monthly_budget_usd': 175.0})
        assert up_ok.status_code == 200 and up_ok.json()['monthly_budget_usd'] == 175.0
        up_over = client.put(f'/api/v1/departments/{team_id}', json={'monthly_budget_usd': 210.0})
        assert up_over.status_code == 422
        shrink_grp = client.put(f'/api/v1/departments/{grp_id}', json={'monthly_budget_usd': 100.0})
        assert shrink_grp.status_code == 422


def test_group_manager_inherits_child_team_management_only(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_DEV_MODE', '1')
    db = _setup_db(tmp_path)
    dept = db.create_department(id='d_root', name='Eng', monthly_budget_usd=500.0, organization_id='org1', unit_type='DEPARTMENT')
    grp1 = db.create_department(id='g_one', name='Group 1', monthly_budget_usd=250.0, organization_id='org1', parent_department_id=dept.id, unit_type='GROUP')
    grp2 = db.create_department(id='g_two', name='Group 2', monthly_budget_usd=250.0, organization_id='org1', parent_department_id=dept.id, unit_type='GROUP')
    t1 = db.create_department(id='t_one', name='Team 1', monthly_budget_usd=100.0, organization_id='org1', parent_department_id=grp1.id, unit_type='TEAM')
    t2 = db.create_department(id='t_two', name='Team 2', monthly_budget_usd=100.0, organization_id='org1', parent_department_id=grp2.id, unit_type='TEAM')

    mgr = db.create_user(id='mgr1', organization_id='org1', email='mgr@example.test', full_name='Group Mgr', role='MANAGER')
    db.add_user_to_department(grp1.id, mgr.id, role='MANAGER')

    op = db.create_user(id='op1', organization_id='org1', email='op@example.test', full_name='Team Op', role='OPERATOR')
    db.add_user_to_department(t1.id, op.id, role='OPERATOR')

    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db

    mgr_token = create_access_token({'sub': mgr.id, 'org_id': 'org1', 'role': 'MANAGER'})
    with TestClient(app, headers={'Authorization': f'Bearer {mgr_token}'}) as client:
        # Group Manager inherits access to child Team 1 and can adjust its budget within Group 1.
        assert client.put(f'/api/v1/departments/{t1.id}', json={'monthly_budget_usd': 120.0}).status_code == 200
        # Group Manager can create a new Team inside Group 1 within remaining $130.
        new_team = client.post('/api/v1/departments', json={
            'name': 'Team 1B', 'monthly_budget_usd': 80.0, 'unit_type': 'TEAM', 'parent_department_id': grp1.id,
        })
        assert new_team.status_code == 201, new_team.text
        # Group Manager CANNOT create a root Department (admin-only).
        assert client.post('/api/v1/departments', json={'name': 'Rogue Dept', 'monthly_budget_usd': 50.0}).status_code == 403
        # Group Manager CANNOT modify Team 2 in sibling Group 2.
        assert client.put(f'/api/v1/departments/{t2.id}', json={'monthly_budget_usd': 50.0}).status_code in (403, 404)

    op_token = create_access_token({'sub': op.id, 'org_id': 'org1', 'role': 'OPERATOR'})
    with TestClient(app, headers={'Authorization': f'Bearer {op_token}'}) as client:
        # Operator cannot update Team 1 budget (masked as 403 or 404 by resource policy).
        assert client.put(f'/api/v1/departments/{t1.id}', json={'monthly_budget_usd': 90.0}).status_code in (403, 404)


def test_postgres_budget_hierarchy_helpers_sorted_locks_and_rollup():
    from storage.postgres_budget_hierarchy import pg_check_ancestor_budgets
    from storage.postgres_live_ports import BudgetExceededError

    depts = {
        'd1': {'id': 'd1', 'name': 'Dept', 'organization_id': 'org1', 'parent_department_id': None, 'monthly_budget_usd': 100.0, 'budget_action': 'HARD_STOP'},
        'g1': {'id': 'g1', 'name': 'Group', 'organization_id': 'org1', 'parent_department_id': 'd1', 'monthly_budget_usd': 50.0, 'budget_action': 'HARD_STOP'},
        't1': {'id': 't1', 'name': 'Team', 'organization_id': 'org1', 'parent_department_id': 'g1', 'monthly_budget_usd': 40.0, 'budget_action': 'HARD_STOP'},
    }
    spend_by_unit = {'d1': 0.0, 'g1': 0.0, 't1': 35.0}
    locks_acquired = []

    class FakeCursor:
        def __init__(self):
            self._one = None
            self._all = []

        def execute(self, query, params=()):
            q = ' '.join(query.split())
            if 'pg_advisory_xact_lock' in q:
                locks_acquired.append(params[1])
            elif 'FROM departments WHERE organization_id = %s AND id = %s' in q:
                self._one = depts.get(params[1])
            elif 'FROM departments WHERE organization_id = %s AND parent_department_id = %s' in q:
                self._all = [{'id': k} for k, v in depts.items() if v['parent_department_id'] == params[1]]
            elif 'FROM workflow_executions' in q:
                self._one = {'total': spend_by_unit.get(params[1], 0.0)}
            elif 'FROM workflow_builder_jobs' in q:
                self._one = {'total': 0.0}
            elif 'GROUP BY r.execution_id' in q:
                self._all = []
            elif 'SUM(reserved_micros)' in q:
                self._one = {'held': 0}

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._all

    cur = FakeCursor()
    # $10 request on Team (spend $35 + $10 = $45 >= Team limit $40) must fail closed and acquire sorted locks.
    with pytest.raises(BudgetExceededError, match="Unit 'Team'"):
        pg_check_ancestor_budgets(cur, 'org1', 't1', 10_000_000, '2026-12%', BudgetExceededError)
    assert locks_acquired == ['d1', 'g1', 't1']


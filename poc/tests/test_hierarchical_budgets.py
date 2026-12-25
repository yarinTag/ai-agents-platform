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

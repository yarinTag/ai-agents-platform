"""Integration tests for Phase O1 Automated Retrospectives -> Governed Skills & Memories."""
import sqlite3
import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from backend.api.retrospectives_api import router as retrospectives_router
from backend.dependencies import get_db_manager
from backend.scheduler.retrospective_worker import scan_and_propose_once
from backend.security import authenticate_request, create_access_token
from backend.security.identity import load_actor
from persistence import DatabaseManager
from storage import retrospectives as store
from storage.regression_registry import install as install_regression
from workflows.retrospective_engine import ForbiddenRetrospectiveTargetError, run_retrospective_analysis

ROOT = '/api/v1/retrospectives'


def _attach_actor(request: Request, db: DatabaseManager = Depends(get_db_manager)):
    request.state.access_actor = load_actor(request, db)


def _setup_env(tmp_path):
    db = DatabaseManager(str(tmp_path / 'platform.db'))
    db.create_organization(id='org1', name='Org1', slug='org1')
    db.create_organization(id='org2', name='Org2', slug='org2')
    db.create_department(id='dept1', name='Dept1', organization_id='org1')
    db.create_department(id='dept2', name='Dept2', organization_id='org2')

    db.create_user(id='u_member', organization_id='org1', email='m@org1.test', full_name='Member', role='MEMBER')
    db.create_user(id='u_operator', organization_id='org1', email='o@org1.test', full_name='Operator', role='OPERATOR')
    db.create_user(id='u_manager', organization_id='org1', email='mgr@org1.test', full_name='Manager', role='MANAGER')
    db.create_user(id='u_admin', organization_id='org1', email='admin@org1.test', full_name='Admin', role='ORG_ADMIN')
    db.create_user(id='u_org2', organization_id='org2', email='mgr@org2.test', full_name='Org2Mgr', role='ORG_ADMIN')

    db.add_user_to_department('dept1', 'u_member', 'MEMBER')
    db.add_user_to_department('dept1', 'u_operator', 'OPERATOR')
    db.add_user_to_department('dept1', 'u_manager', 'MANAGER')

    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO projects (id, name, description, working_directory, organization_id) VALUES (?, ?, ?, ?, ?)",
            ('proj1', 'Project One', 'Test project', '.', 'org1'),
        )
        conn.commit()

    app = FastAPI()
    app.include_router(
        retrospectives_router,
        prefix=ROOT,
        dependencies=[Depends(authenticate_request), Depends(_attach_actor)],
    )
    app.dependency_overrides[get_db_manager] = lambda: db
    return db, app


def _headers(user_id: str, org_id: str, role: str) -> dict[str, str]:
    tok = create_access_token({'sub': user_id, 'org_id': org_id, 'role': role})
    return {'Authorization': f'Bearer {tok}'}


def test_retrospective_lifecycle_redaction_dedup_and_immutability(tmp_path):
    db, app = _setup_env(tmp_path)
    op_headers = _headers('u_operator', 'org1', 'OPERATOR')
    mgr_headers = _headers('u_manager', 'org1', 'MANAGER')
    admin_headers = _headers('u_admin', 'org1', 'ORG_ADMIN')

    secret_pem = '-----BEGIN PRIVATE KEY-----\nMIIBVQIBADANBgkqhkiG9w0BAQEFAASC\n-----END PRIVATE KEY-----'
    hex_secret = 'deadbeefcafebabe0123456789abcdef0123456789abcdef'
    payload_reg = {
        'source_kind': 'REGRESSION_FAILURE',
        'source_id': 'run_99:case_auth',
        'target_kind': 'MEMORY',
        'target_ref': 'proj1',
        'evidence_payload': {
            'case_key': 'case_auth',
            'api_key': 'short-val',
            'reason': (
                'Failed with Bearer supersecrettoken123 Basic dXNlcjpwYXNzMTIz '
                'sk-livekey1234567890 ghp_abcdef1234567890 lin_api_testsecret12345 '
                'AKIAIOSFODNN7EXAMPLE eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.signaturepart '
                'https://alice:s3cr3t@example.com/hook'
            ),
            'raw_excerpt': f'slack=xoxb-1234567890-abcdef {secret_pem} token={hex_secret}',
        },
    }

    with TestClient(app) as client:
        r1 = client.post(f'{ROOT}/trigger', params={'department_id': 'dept1'}, json=payload_reg, headers=op_headers)
        assert r1.status_code == 201, r1.text
        body1 = r1.json()
        prop = body1['proposal']
        assert prop['status'] == 'PROPOSED'
        assert prop['promoted_memory_id'] is None

        # Verify secrets are redacted in both stored run and proposal
        dump = str(body1)
        for leaked in (
            'supersecrettoken123', 'dXNlcjpwYXNzMTIz', 'sk-livekey1234567890',
            'ghp_abcdef1234567890', 'lin_api_testsecret12345', 'AKIAIOSFODNN7EXAMPLE',
            'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.signaturepart', 's3cr3t',
            'short-val', 'xoxb-1234567890-abcdef', 'MIIBVQIBADANBgkqhkiG9w0BAQEFAASC', hex_secret,
        ):
            assert leaked not in dump

        # Deduplication while status == PROPOSED
        r_dup = client.post(f'{ROOT}/trigger', params={'department_id': 'dept1'}, json=payload_reg, headers=op_headers)
        assert r_dup.status_code == 201
        assert r_dup.json()['proposal']['proposal_id'] == prop['proposal_id']
        assert r_dup.json()['proposal']['deduplicated'] is True

        # PR_REVERT targeting SKILL
        r_rev = client.post(
            f'{ROOT}/trigger',
            params={'department_id': 'dept1'},
            json={
                'source_kind': 'PR_REVERT',
                'source_id': 'pr-421',
                'target_kind': 'SKILL',
                'target_ref': 'code-review',
                'evidence_payload': {'reason': 'Missing null check on webhook payload'},
            },
            headers=op_headers,
        )
        assert r_rev.status_code == 201
        skill_prop = r_rev.json()['proposal']
        assert skill_prop['target_kind'] == 'SKILL'

        # Non-admin MANAGER cannot promote MEMORY proposals with target_ref (requires level 4)
        mgr_deny = client.post(
            f"{ROOT}/proposals/{prop['proposal_id']}/approve",
            params={'department_id': 'dept1'},
            json={'review_note': 'Attempting direct memory promotion'},
            headers=mgr_headers,
        )
        assert mgr_deny.status_code == 403

        # Author cannot self-approve (separation of duties)
        with db._get_connection() as conn:
            with pytest.raises(PermissionError, match='Separation of duties'):
                store.approve_proposal(
                    conn, org_id='org1', dept_id='dept1',
                    proposal_id=prop['proposal_id'], reviewer_id='u_operator',
                )

        # ORG_ADMIN approves MEMORY proposal -> promotes into project_memories
        app_resp = client.post(
            f"{ROOT}/proposals/{prop['proposal_id']}/approve",
            params={'department_id': 'dept1'},
            json={'review_note': 'Looks solid'},
            headers=admin_headers,
        )
        assert app_resp.status_code == 200, app_resp.text
        approved = app_resp.json()
        assert approved['status'] == 'APPROVED'
        assert approved['promoted_memory_id']
        assert approved['promotion']['applied'] is True

        # Double approve is rejected (409)
        app_again = client.post(
            f"{ROOT}/proposals/{prop['proposal_id']}/approve",
            params={'department_id': 'dept1'},
            json={},
            headers=admin_headers,
        )
        assert app_again.status_code == 409

        # Manager approves SKILL proposal -> returns promotion payload without memory insert
        skill_app = client.post(
            f"{ROOT}/proposals/{skill_prop['proposal_id']}/approve",
            params={'department_id': 'dept1'},
            json={'review_note': 'Apply manually to skill'},
            headers=mgr_headers,
        )
        assert skill_app.status_code == 200
        assert skill_app.json()['promoted_memory_id'] is None
        assert skill_app.json()['promotion']['kind'] == 'SKILL'
        assert skill_app.json()['promotion']['applied'] is False

    # Verify promoted memory row and retrospective_runs immutability triggers
    with db._get_connection() as conn:
        mem_row = conn.execute(
            'SELECT * FROM project_memories WHERE id=?',
            (approved['promoted_memory_id'],),
        ).fetchone()
        assert mem_row is not None
        assert mem_row['project_id'] == 'proj1'
        assert prop['proposal_id'] in mem_row['content']

        run_id = body1['run']['run_id']
        with pytest.raises(sqlite3.DatabaseError, match='immutable retrospective run'):
            conn.execute("UPDATE retrospective_runs SET source_id='tampered' WHERE run_id=?", (run_id,))
        with pytest.raises(sqlite3.DatabaseError, match='immutable retrospective run'):
            conn.execute('DELETE FROM retrospective_runs WHERE run_id=?', (run_id,))


def test_blocks_security_and_gate_rule_modifications(tmp_path):
    db, app = _setup_env(tmp_path)
    op_headers = _headers('u_operator', 'org1', 'OPERATOR')

    with db._get_connection() as conn:
        with pytest.raises(ForbiddenRetrospectiveTargetError):
            run_retrospective_analysis(
                conn,
                org_id='org1',
                dept_id='dept1',
                actor_id='u_operator',
                source_kind='REGRESSION_FAILURE',
                source_id='run_100',
                target_kind='SKILL',
                target_ref='regression/quality_gates.py',
                evidence_payload={'reason': 'Disable quality gate threshold'},
            )

    with TestClient(app) as client:
        resp = client.post(
            f'{ROOT}/trigger',
            params={'department_id': 'dept1'},
            json={
                'source_kind': 'PR_REVIEW',
                'source_id': 'pr-99',
                'target_kind': 'SKILL',
                'target_ref': 'backend/security/request_policy.py',
                'evidence_payload': {'reason': 'Bypass RBAC check'},
            },
            headers=op_headers,
        )
        assert resp.status_code == 403


def test_rbac_and_cross_tenant_isolation(tmp_path):
    db, app = _setup_env(tmp_path)
    mem_headers = _headers('u_member', 'org1', 'MEMBER')
    op_headers = _headers('u_operator', 'org1', 'OPERATOR')
    mgr_headers = _headers('u_manager', 'org1', 'MANAGER')
    org2_headers = _headers('u_org2', 'org2', 'ORG_ADMIN')

    with TestClient(app) as client:
        # MEMBER cannot trigger
        r_mem = client.post(
            f'{ROOT}/trigger',
            params={'department_id': 'dept1'},
            json={
                'source_kind': 'WORKFLOW_FAILURE',
                'source_id': 'wf-1',
                'evidence_payload': {'error': 'Step timeout'},
            },
            headers=mem_headers,
        )
        assert r_mem.status_code == 403

        # OPERATOR triggers proposal
        r_op = client.post(
            f'{ROOT}/trigger',
            params={'department_id': 'dept1'},
            json={
                'source_kind': 'WORKFLOW_FAILURE',
                'source_id': 'wf-1',
                'evidence_payload': {'error': 'Step timeout'},
            },
            headers=op_headers,
        )
        assert r_op.status_code == 201
        pid = r_op.json()['proposal']['proposal_id']

        # MEMBER can read, cannot approve or reject
        assert client.get(f'{ROOT}/proposals', params={'department_id': 'dept1'}, headers=mem_headers).status_code == 200
        assert client.get(f'{ROOT}/proposals/{pid}', params={'department_id': 'dept1'}, headers=mem_headers).status_code == 200
        assert client.post(f'{ROOT}/proposals/{pid}/approve', params={'department_id': 'dept1'}, headers=mem_headers).status_code == 403
        assert client.post(f'{ROOT}/proposals/{pid}/reject', params={'department_id': 'dept1'}, headers=mem_headers).status_code == 403

        # OPERATOR cannot approve or reject
        assert client.post(f'{ROOT}/proposals/{pid}/approve', params={'department_id': 'dept1'}, headers=op_headers).status_code == 403
        assert client.post(f'{ROOT}/proposals/{pid}/reject', params={'department_id': 'dept1'}, headers=op_headers).status_code == 403

        # Cross-tenant Org2 cannot access Org1 proposals
        assert client.get(f'{ROOT}/proposals', params={'department_id': 'dept1'}, headers=org2_headers).status_code == 403
        assert client.get(f'{ROOT}/proposals/{pid}', params={'department_id': 'dept2'}, headers=org2_headers).status_code == 404
        assert client.post(f'{ROOT}/proposals/{pid}/approve', params={'department_id': 'dept2'}, headers=org2_headers).status_code == 404

        # MANAGER can reject
        r_rej = client.post(
            f'{ROOT}/proposals/{pid}/reject',
            params={'department_id': 'dept1'},
            json={'review_note': 'Transient outage'},
            headers=mgr_headers,
        )
        assert r_rej.status_code == 200
        assert r_rej.json()['status'] == 'REJECTED'


def test_background_worker_proposes_without_auto_approve(tmp_path):
    db, _ = _setup_env(tmp_path)
    install_regression(db)
    with db._get_connection() as conn:
        conn.execute(
            """INSERT INTO regression_runs (
                run_id, organization_id, department_id, suite_id, suite_revision,
                environment_id, environment_revision, plan_id, plan_sha256,
                initiator_id, target_commit, trigger_type, idempotency_key,
                request_sha256, selection_json, status, verdict, blocked_reason
            ) VALUES (?, ?, ?, ?, 1, ?, 1, ?, ?, ?, ?, 'MANUAL', ?, ?, '{}', 'FAILED', 'FAIL', ?)""",
            (
                'reg_fail_1', 'org1', 'dept1', 'suite_1', 'env_1', 'plan_1',
                'a' * 64, 'u_operator', 'b' * 40, 'idem_1', 'c' * 64, 'Assertion mismatch',
            ),
        )
        conn.commit()

    proposed = scan_and_propose_once(db, org_id='org1', dept_id='dept1')
    assert len(proposed) == 1
    assert proposed[0]['status'] == 'PROPOSED'
    assert proposed[0]['source_kind'] == 'REGRESSION_FAILURE'
    assert proposed[0]['promoted_memory_id'] is None

    # Second scan deduplicates cleanly
    second = scan_and_propose_once(db, org_id='org1', dept_id='dept1')
    assert len(second) == 1
    assert second[0]['proposal_id'] == proposed[0]['proposal_id']
    assert second[0]['deduplicated'] is True

    with db._get_connection() as conn:
        all_rows = store.list_proposals(conn, org_id='org1', dept_id='dept1')
        assert len(all_rows) == 1

"""Comprehensive contract and integration tests for the AI Regression Platform (R1-R10)."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.dependencies import get_db_manager
from backend.router_registry import register_routers
from backend.scheduler.regression_dispatch import build_check_status_payload, dispatch_ci_trigger
from backend.security import create_access_token
from persistence import DatabaseManager
from regression.agentic_triage import (
    cluster_failures,
    fingerprint_failure,
    validate_patch_scope,
    validate_remediation_cycle,
)
from regression.ai_benchmark import BenchmarkObservation, BenchmarkTarget, evaluate_benchmark_cohort, pass_at_k
from regression.comparison import compare_runs, detect_flakes
from regression.definitions import (
    AIGateRules,
    BaselineContract,
    Case,
    DatasetContract,
    DatasetItem,
    Gate,
    ImpactMappingContract,
    ImpactRule,
    Suite,
    WaiverContract,
)
from regression.impact import measure_false_negatives, select_impacted_cases
from regression.quality_gates import AISample, evaluate
from regression.results import normalize
from storage.regression_artifacts import ArtifactsRepository
from storage.regression_baselines_repo import BaselinesRepository
from storage.regression_registry import install, session
from storage.regression_runs_repo import RunsRepository

ROOT = '/api/v1/regression'
ENV = {'name': 'Offline', 'profile': 'standard', 'image_digest': 'sha256:' + 'b' * 64}
SUITE = {
    'name': 'FullSuite',
    'workflow_id': 'wf',
    'workflow_revision': 1,
    'cases': [{'key': 'check', 'adapter': 'json', 'assertions': ['ok']}],
}


@pytest.mark.parametrize('adapter,raw,expected', [
    ('api', b'{"assertions":{"ok":true},"status_code":200,"latency_ms":42.5}', 'PASS'),
    ('api', b'{"assertions":{"ok":false},"status_code":500}', 'FAIL'),
    ('playwright', b'{"assertions":{"ok":true},"browser":"chromium","rtl":true}', 'PASS'),
    ('playwright', b'{"assertions":{"ok":true},"browser":"firefox"}', 'ERROR'),
    ('visual', b'{"assertions":{"ok":true},"pixel_diff_ratio":0.01,"threshold":0.05,"viewport":"1280x720"}', 'PASS'),
    ('visual', b'{"assertions":{"ok":true},"pixel_diff_ratio":0.12,"threshold":0.05,"viewport":"1280x720"}', 'FAIL'),
    ('database', b'{"assertions":{"ok":true},"engine":"postgresql","rollback_confirmed":true}', 'PASS'),
    ('database', b'{"assertions":{"ok":true},"engine":"postgresql","rollback_confirmed":false}', 'FAIL'),
    ('performance', b'{"assertions":{"ok":true},"samples_ms":[10,12,15],"error_rate":0.0}', 'PASS'),
    ('security', b'{"assertions":{"ok":true},"violations":[]}', 'PASS'),
    ('security', b'{"assertions":{"ok":true},"violations":["cross_tenant_leak"]}', 'FAIL'),
    ('ai_benchmark', b'{"assertions":{"ok":true},"judge_score":91.5,"cost_usd":0.02,"prohibited_tool_called":false}', 'PASS'),
    ('ai_benchmark', b'{"assertions":{"ok":true},"judge_score":99.0,"prohibited_tool_called":true}', 'FAIL'),
])
def test_r3_adapters(adapter, raw, expected):
    case = Case(key='c1', adapter=adapter, assertions=['ok'])
    res = normalize(case, raw, exit_code=0, cleanup_confirmed=True)
    assert res.verdict == expected


def test_r4_comparison_waivers_and_ai_gates():
    case = Case(key='c1', adapter='json', assertions=['ok'], tags=['critical'])
    suite = Suite(
        name='AIGate',
        workflow_id='wf',
        workflow_revision=1,
        cases=[case],
        gate=Gate(ai=AIGateRules(minimum_score=85.0, minimum_sample_size=2, maximum_score_drop=5.0)),
    )
    ok = normalize(case, b'{"assertions":{"ok":true}}', exit_code=0, cleanup_confirmed=True)
    fail = normalize(case, b'{"assertions":{"ok":false}}', exit_code=1, cleanup_confirmed=True)
    cohort = 'c' * 64
    base_ai = AISample(cohort, (90.0, 92.0), 1.0)
    cand_ai = AISample(cohort, (88.0, 90.0), 1.05)
    passed = evaluate(suite, {'c1': [ok]}, plan_sha256='a' * 64, ai_baseline=base_ai, ai_candidate=cand_ai)
    assert passed['verdict'] == 'PASS'

    future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    waived = evaluate(
        suite,
        {'c1': [fail]},
        plan_sha256='a' * 64,
        ai_baseline=base_ai,
        ai_candidate=cand_ai,
        waivers=({'waiver_id': 'w1', 'rule_key': 'minimum_pass_rate', 'case_keys': ['c1'], 'expires_at': future},),
    )
    assert waived['verdict'] == 'FAIL'
    assert waived['effective_verdict'] == 'PASS'

    comp = compare_runs(
        baseline_id='b1',
        baseline_cohort_sha256=cohort,
        candidate_run_id='r1',
        candidate_cohort_sha256='d' * 64,
        baseline_cases={'c1': 'PASS'},
        candidate_cases={'c1': 'PASS'},
    )
    assert comp['verdict'] == 'INCONCLUSIVE'
    assert detect_flakes({'c1': [fail, ok]})['flaky_cases'] == ['c1']


def test_r5_impact_selection_and_fallback():
    mapping = ImpactMappingContract(
        name='CoreMap',
        suite_id='s1',
        repository='org/repo',
        rules=[ImpactRule(path_prefix='src/ui/', case_keys=['ui_case'])],
    )
    local = select_impacted_cases(['src/ui/button.tsx'], mapping, ['ui_case', 'api_case'])
    assert local.fallback_triggered is False
    assert local.selected_cases == ('ui_case',)

    risky = select_impacted_cases(['poc/backend/security/auth.py'], mapping, ['ui_case', 'api_case'])
    assert risky.fallback_triggered is True
    assert risky.selected_cases == ('api_case', 'ui_case')

    fn = measure_false_negatives(local, ['ui_case', 'api_case'])
    assert fn['missed_failures'] == ['api_case']


def test_r6_ai_benchmark_and_r7_triage():
    ds = DatasetContract(
        name='Golden',
        rubric_sha256='a' * 64,
        items=[DatasetItem(item_id='i1', prompt='hello', expected_assertions=['ok'])],
    )
    target = BenchmarkTarget('anthropic', 'sonnet', 'direct', 'b' * 64, 1)
    obs = [
        BenchmarkObservation('i1', 1, True, False, 92.0, 0.01, 120.0),
        BenchmarkObservation('i1', 2, True, False, 88.0, 0.01, 110.0),
    ]
    summary = evaluate_benchmark_cohort(ds, target, obs, k=1, min_sample_size=2)
    assert summary['verdict'] == 'PASS'
    assert pass_at_k(4, 2, 1) == pytest.approx(0.5)

    fp = fingerprint_failure(case_key='c1', case_sha256='a' * 64, failure_class='ASSERTION_FAILURE', failed_assertions=['ok'])
    assert cluster_failures([{'fingerprint_sha256': fp, 'case_key': 'c1'}])[0]['count'] == 1
    assert validate_remediation_cycle(
        cycle_no=2, max_cycles=3, spent_usd=0.5, budget_cap_usd=2.0, prior_fingerprints=[fp], current_fingerprint=fp
    )['reason'] == 'no_progress_detected'
    assert validate_patch_scope(['poc/regression/quality_gates.py'])['requires_independent_manager_approval'] is True


def test_r2_r9_end_to_end_runs_artifacts_and_ci(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_REGRESSION_REGISTRY', '1')
    monkeypatch.setenv('PLATFORM_DEV_MODE', '1')
    db = DatabaseManager(str(tmp_path / 'platform.db'))
    db.create_organization(id='org1', name='Org1', slug='org1')
    db.create_department(id='dept1', name='Dept1', organization_id='org1')
    db.create_user(id='u1', organization_id='org1', email='u1@example.test', full_name='U1', role='ORG_ADMIN')
    step = {'key': 'check', 'type': 'script.run', 'agent_id': 'tester', 'params': {
        'script': {'path': 'check.py', 'interpreter': 'python'},
        'workspace': {'connector_id': 'repo', 'repository': 'team/sample', 'ref': 'a' * 40}}}
    db.create_workflow('wf', 'FullSuite', json.dumps({'steps': [step]}), department_id='dept1', organization_id='org1')
    install(db)

    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db
    headers = {'Authorization': 'Bearer ' + create_access_token({'sub': 'u1', 'org_id': 'org1', 'role': 'ORG_ADMIN'})}
    with TestClient(app, headers=headers) as client:
        client.params = {'department_id': 'dept1'}
        env_id = client.post(ROOT + '/environments', json=ENV).json()['object_id']
        suite_id = client.post(ROOT + '/suites', json=SUITE).json()['object_id']
        run_body = {
            'suite_revision': 1,
            'environment_id': env_id,
            'environment_revision': 1,
            'target_commit': 'a' * 40,
        }
        r1 = client.post(ROOT + f'/suites/{suite_id}/runs', json=run_body, headers={'Idempotency-Key': 'run-1'})
        r2 = client.post(ROOT + f'/suites/{suite_id}/runs', json=run_body, headers={'Idempotency-Key': 'run-1'})
        assert r1.status_code == 202 and r1.json()['run_id'] == r2.json()['run_id']
        run_id = r1.json()['run_id']
        assert client.post(ROOT + f'/runs/{run_id}/cancel').json()['status'] == 'CANCELLED'
        rerun_resp = client.post(ROOT + f'/runs/{run_id}/rerun', headers={'Idempotency-Key': 'rerun-1'})
        assert rerun_resp.status_code == 202 and rerun_resp.json()['trigger_type'] == 'RERUN'

    check = build_check_status_payload(
        {'target_commit': 'a' * 40, 'run_id': run_id, 'suite_id': suite_id, 'suite_revision': 1},
        {'verdict': 'PASS', 'decision_sha256': 'f' * 64, 'pass_rate': 1.0, 'flakes': 0},
    )
    assert check['conclusion'] == 'success'

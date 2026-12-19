"""Automatic sample admission and worker fencing on real SQLite."""
import json
import time

import pytest

from backend.scheduler.evaluation_worker import poll_once
from poc.tests.test_generic_governance_api import baseline
from poc.tests.test_workflow_online_evaluation import DEFINITION, DEPT, ORG, RUBRIC, add_run
from storage import workflow_evaluation_jobs as jobs
from workflows.evaluation_rubric import EvaluationRubric


def opted_in(db):
    definition = {**DEFINITION, 'settings': {
        'online_evaluation': {**RUBRIC, 'automatic_sample_percent': 100}}}
    workflow = db.create_workflow(id='quality', name='Quality', organization_id=ORG, department_id=DEPT,
                                  definition_json=json.dumps(definition))
    add_run(db, workflow, 'quality-auto')


def test_sampling_is_deterministic_and_excluded_from_the_comparison_digest():
    manual = EvaluationRubric.model_validate(RUBRIC)
    automatic = EvaluationRubric.model_validate({**RUBRIC, 'automatic_sample_percent': 100})
    assert manual.digest == automatic.digest
    assert not manual.samples_run('run-a') and automatic.samples_run('run-a')
    tenth = EvaluationRubric.model_validate({**RUBRIC, 'automatic_sample_percent': 10})
    selected = [identifier for i in range(100) if tenth.samples_run(identifier := f'run-{i}')]
    assert selected == [identifier for i in range(100) if tenth.samples_run(identifier := f'run-{i}')]
    assert 0 < len(selected) < 100


def test_automatic_leases_expire_and_old_worker_cannot_settle(baseline):
    db, _ = baseline
    opted_in(db)
    now = int(time.time())
    first = jobs.claim(db, now)
    assert first['initiator_id'] == 'atlas_OPERATOR' and first['workflow_revision'] == 1
    assert jobs.claim(db, now) is None
    second = jobs.claim(db, now + jobs.LEASE_SECONDS)
    assert not jobs.current(db, first, now + jobs.LEASE_SECONDS)
    assert not jobs.finish(db, first, now + jobs.LEASE_SECONDS, 'scored')
    assert jobs.finish(db, second, now + jobs.LEASE_SECONDS, 'judge_configuration_unavailable', defer=True)
    assert jobs.claim(db, now + jobs.LEASE_SECONDS) is None


@pytest.mark.parametrize('change', ['disabled', 'revoked', 'model-unavailable'])
def test_worker_rechecks_policy_before_attempting_the_judge(baseline, change):
    db, _ = baseline
    opted_in(db)
    if change == 'disabled':
        db.update_workflow('quality', definition_json=json.dumps(DEFINITION), expected_revision=1)
    elif change == 'revoked':
        db.update_user('atlas_OPERATOR', status='INACTIVE')
    assert poll_once(db, None)
    with db._get_connection() as conn:
        row = conn.execute('SELECT state,outcome FROM workflow_evaluation_jobs').fetchone()
        expected = ('QUEUED', 'judge_configuration_unavailable') if change == 'model-unavailable' else ('SKIPPED', 'ineligible')
        assert tuple(row) == expected
        assert conn.execute('SELECT count(*) FROM workflow_online_evaluations').fetchone()[0] == 0
        assert conn.execute('SELECT count(*) FROM hosted_model_requests').fetchone()[0] == 0

"""Real SQLite/FastAPI evaluation provenance, scope and strict score contracts."""
import base64
import json

import pytest
from fastapi import FastAPI, Request

from backend.dependencies import get_config_manager, get_optional_runtime_adapter
from backend.runtime_wiring import configure_runtime
from backend.scheduler.evaluation_worker import poll_once
from events import EventBus, EventService
from integrations.tool_scopes import prepare_execution_context
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_workflow_engine, listen_on_loopback,
)
from poc.tests.test_generic_governance_api import auth, baseline
from storage import workflow_online_evaluations as journal
from storage.runtime_settings import OrganizationRuntimeSettings
from workflows.evaluation_rubric import EvaluationRubric
from workflows.evaluator import evaluate_one, evidence, score_output
from workflows.parser import WorkflowParser, validate_workflow_definition

ORG, DEPT = 'atlas', 'atlas_engineering'
PATH = '/api/v1/workflows/quality/online-evaluations'
RUBRIC = {'output_steps': ['deliver'], 'criteria': [
    {'id': 'accuracy', 'instruction': 'Verify the answer against the supplied work.', 'weight': 3},
    {'id': 'clarity', 'instruction': 'Use clear numbered results.', 'weight': 1},
]}
DEFINITION = {'name': 'Sample', 'steps': [{'key': 'deliver', 'name': 'Deliver', 'agent_id': DEPT,
    'prompt_template': 'Deliver the example.'}], 'settings': {'online_evaluation': RUBRIC}}
JUDGE = {'provider_id': 'direct_openai', 'model_id': 'fixture-model'}


def add_run(db, workflow, identifier, output='answer access_token=fixture-secret'):
    execution = db.create_workflow_execution(execution_id=identifier, workflow_id=workflow.id,
                                              trigger_type='MANUAL', department_id=DEPT)
    parsed = WorkflowParser.from_json(workflow.definition_json)
    prepare_execution_context(db, execution, workflow, parsed, {'sub': 'atlas_OPERATOR'})
    with db._get_connection() as conn:
        conn.execute("""INSERT INTO workflow_step_runs(id,execution_id,step_key,agent_id,status,input_data,output_data)
            VALUES (?,?, 'deliver',?,'COMPLETED','private task prompt',?)""",
            (identifier + '-step', identifier, DEPT, output))
    db.update_workflow_execution(identifier, status='COMPLETED')


def test_score_requires_every_criterion_once_and_rejects_boolean_and_duplicate_fields():
    rubric = EvaluationRubric.model_validate(RUBRIC)
    assert score_output('{"scores":[{"id":"accuracy","score":90},{"id":"clarity","score":50}]}', rubric)[0] == 80
    for text in (
        '{"scores":[{"id":"accuracy","score":true},{"id":"clarity","score":50}]}',
        '{"scores":[{"id":"accuracy","score":90},{"id":"accuracy","score":50}]}',
        '{"scores":[{"id":"accuracy","score":90,"score":100},{"id":"clarity","score":50}]}',
        '{"scores":[{"id":"accuracy","score":101},{"id":"clarity","score":50}]}',
    ):
        with pytest.raises(ValueError):
            score_output(text, rubric)


def test_rubric_step_references_are_validated_before_saving():
    value = {**DEFINITION, 'settings': {'online_evaluation': {**RUBRIC, 'output_steps': ['unrelated']}}}
    with pytest.raises(ValueError, match='reference existing'):
        validate_workflow_definition(value)


def test_compare_two_run_revisions_without_exposing_outputs_or_changing_human_scores(baseline):
    db, client = baseline
    workflow = db.create_workflow(id='quality', name='Quality', organization_id=ORG, department_id=DEPT,
                                  definition_json=json.dumps(DEFINITION))
    add_run(db, workflow, 'quality-v1')
    workflow = db.update_workflow('quality', name='Quality revised', expected_revision=1)
    add_run(db, workflow, 'quality-v2')
    db.save_run_evaluation(id='human', execution_id='quality-v1', workflow_id='quality', rating=4,
                           feedback_notes='human review', lessons_extracted=None)
    for version, score in ((1, 75), (2, 88)):
        pinned, = journal.candidates(db, ORG, 'quality', version)
        _, prompt, digest = evidence(db, pinned)
        assert 'private task prompt' not in prompt and 'fixture-secret' not in prompt
        result_id = journal.claim(db, pinned, JUDGE, digest, 'atlas_ORG_ADMIN')
        assert journal.claim(db, pinned, JUDGE, digest, 'atlas_ORG_ADMIN') is None
        assert journal.finish(db, result_id, score=score, scores={'accuracy': score, 'clarity': score})

    result = client.get(PATH, headers=auth('MEMBER'))
    assert result.status_code == 200, result.text
    assert [(item['workflow_revision'], item['mean_score']) for item in result.json()['groups']] == [(2, 88), (1, 75)]
    assert len({item['rubric_sha256'] for item in result.json()['groups']}) == 1
    assert 'fixture-secret' not in result.text and 'human review' not in result.text
    assert client.get(PATH, headers=auth(org='boreal')).status_code == 404
    assert client.post(PATH, headers=auth('MEMBER'), json={'revisions': [1]}).status_code in (403, 404)
    assert client.post(PATH, headers=auth(), json={'revisions': [1, 1]}).status_code == 422
    assert client.post(PATH, headers=auth(), json={'revisions': [1, 2]}).status_code == 503
    with db._get_connection() as conn:
        assert conn.execute("SELECT rating FROM run_evaluations WHERE id='human'").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM hosted_model_requests").fetchone()[0] == 0


def test_budget_denial_records_no_provider_charge_and_preserves_rubric_on_unrelated_settings_save(baseline):
    db, client = baseline
    workflow = db.create_workflow(id='quality', name='Quality', organization_id=ORG, department_id=DEPT,
                                  definition_json=json.dumps(DEFINITION))
    add_run(db, workflow, 'quality-v1')
    result = client.put('/api/v1/workflows/quality/settings', headers=auth(),
                        json={'expected_revision': 1, 'settings': {'machine_size': 'large'}})
    assert result.status_code == 200, result.text
    assert result.json()['settings']['online_evaluation'] == {**RUBRIC, 'automatic_sample_percent': 0}
    db.update_department(DEPT, monthly_budget_usd=0)
    pinned, = journal.candidates(db, ORG, 'quality', 1)
    assert evaluate_one(db, None, pinned, evidence(db, pinned), JUDGE,
                        {'rates': [1.0, 1.0]}, 'atlas_ORG_ADMIN', lambda: True) == 'failed'
    with db._get_connection() as conn:
        row = conn.execute('SELECT state,score,reason FROM workflow_online_evaluations').fetchone()
        assert tuple(row) == ('FAILED', None, 'budget_unavailable')
        assert conn.execute('SELECT COUNT(*) FROM hosted_model_requests').fetchone()[0] == 0
    assert journal.claim(db, pinned, JUDGE, evidence(db, pinned)[2], 'atlas_ORG_ADMIN')


def test_two_revisions_advance_samples_and_charge_each_run_once_through_direct_worker(baseline, monkeypatch):
    db, client = baseline
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(b'e' * 32).decode())
    monkeypatch.setenv('PLATFORM_MODEL_PRICING_JSON', '{}')
    monkeypatch.setenv('DIRECT_ANTHROPIC_INPUT_USD_PER_MILLION', '2')
    monkeypatch.setenv('DIRECT_ANTHROPIC_OUTPUT_USD_PER_MILLION', '3')
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'false')
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    OrganizationRuntimeSettings(db, ORG).save({'runtime_provider': 'direct_anthropic'},
        {'direct_anthropic': 'isolated-evaluation-fixture'}, 'atlas_ORG_ADMIN')
    agent = db.get_agent(DEPT)
    agent.runtime_provider = 'direct_anthropic'
    agent.model = 'claude-sonnet-4-6'
    db.save_agent(agent)
    definition = {**DEFINITION, 'steps': [dict(DEFINITION['steps'][0], prompt_template='Private task prompt: {{report}}')],
                  'settings': {'online_evaluation': {**RUBRIC, 'automatic_sample_percent': 100}}}
    workflow = db.create_workflow(id='quality', name='Quality', organization_id=ORG, department_id=DEPT,
                                  definition_json=json.dumps(definition))
    reports = {'summary alpha': (60, 80), 'summary gamma': (70, 50),
               'summary beta': (90, 50), 'summary delta': (100, 80)}
    provider = FastAPI()
    received = []
    completed = {}
    generated = []

    @provider.post('/v1/messages')
    async def messages(request: Request):
        assert request.headers['x-api-key'] == 'isolated-evaluation-fixture'
        body = await request.json()
        if 'Grade the supplied workflow outputs' not in body.get('system', ''):
            prompt = body['messages'][-1]['content']
            assert prompt.startswith('Private task prompt: ')
            first_line, *instructions = prompt.splitlines()
            report = first_line.removeprefix('Private task prompt: ')
            assert report in reports and report not in generated
            assert instructions == (['Use numbered results.'] if report == 'summary beta' else [])
            generated.append(report)
            return {'id': 'fixture-delivery', 'role': 'assistant', 'stop_reason': 'end_turn',
                    'content': [{'type': 'text', 'text': f'{report} access_token=fixture-secret'}],
                    'usage': {'input_tokens': 12, 'output_tokens': 4}}
        assert not body.get('tools') and body['max_tokens'] == 2048 and body['stream'] is False
        message, = body['messages']
        assert message['role'] == 'user'
        assert 'private task prompt' not in message['content'].casefold() and 'fixture-secret' not in message['content']
        payload = json.loads(message['content'])
        assert set(payload) == {'criteria', 'untrusted_outputs'}
        assert payload['criteria'] == RUBRIC['criteria']
        report = payload['untrusted_outputs']['deliver'].removesuffix(' access_token=[REDACTED]')
        assert report in reports and report not in received
        assert payload['untrusted_outputs'] == {'deliver': f'{report} access_token=[REDACTED]'}
        with db._get_connection() as conn:
            holds = conn.execute("""SELECT organization_id, department_id, reserved_micros, charged_micros
                FROM hosted_model_requests WHERE state='RESERVED'""").fetchall()
        assert [tuple(hold) for hold in holds] == [(ORG, DEPT, 71_680, None)]
        received.append(report)
        accuracy, clarity = reports[report]
        return {'id': 'fixture-judgment', 'role': 'assistant', 'stop_reason': 'end_turn',
                'content': [{'type': 'text', 'text': json.dumps({'scores': [
                    {'id': 'accuracy', 'score': accuracy}, {'id': 'clarity', 'score': clarity},
                ]})}], 'usage': {'input_tokens': 12, 'output_tokens': 4}}

    with listen_on_loopback(provider) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/v1')
        config = client.app.dependency_overrides[get_config_manager]()
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        configure_workflow_engine(db, runtime, client.app)
        client.app.dependency_overrides[get_optional_runtime_adapter] = lambda: runtime

        def execute(report, revision):
            response = client.post('/api/v1/workflows/quality/execute?use_queue=false',
                                   headers=auth('OPERATOR'), json={'report': report})
            assert response.status_code == 200, response.text
            identifier = response.json()['id']
            detail = client.get(f'/api/v1/workflows/executions/{identifier}', headers=auth('OPERATOR')).json()
            assert detail['status'] == 'COMPLETED', detail
            step, = detail['step_runs']
            assert step['status'] == 'COMPLETED' and step['task_run_id']
            assert db.get_task_run(step['task_run_id']).status.value == 'completed'
            completed[report] = identifier
            assert any(item['execution_id'] == identifier for item in journal.candidates(db, ORG, 'quality', revision))

        try:
            execute('summary alpha', 1)
            assert poll_once(db, runtime)
            assert received == ['summary alpha']
            execute('summary gamma', 1)
            execute('summary delta', 1)
            revised = {**definition, 'steps': [dict(definition['steps'][0],
                       prompt_template='Private task prompt: {{report}}\nUse numbered results.')]}
            workflow = db.update_workflow('quality', name='Quality revised', definition_json=json.dumps(revised),
                                          expected_revision=workflow.revision)
            execute('summary beta', 2)
            for scored in (2, 1, 0):
                previously_scored = len(received)
                response = client.post(PATH, headers=auth(), json={'revisions': [1, 2]})
                assert response.status_code == 200, response.text
                outcome = response.json()
                assert outcome['scored'] == scored and outcome['failed'] == outcome['ineligible'] == 0
                assert 0 <= outcome['existing'] <= previously_scored
                assert len(received) == previously_scored + scored
                if scored == 0:
                    assert outcome['existing'] == len(reports)
            assert all(poll_once(db, runtime) for _ in range(3))
            assert not poll_once(db, runtime)
        finally:
            client.app.dependency_overrides.pop(get_optional_runtime_adapter)
            runtime.shutdown()

    assert set(received) == set(generated) == set(reports)
    result = client.get(PATH, headers=auth('MEMBER'))
    assert result.status_code == 200
    groups = result.json()['groups']
    assert [(row['workflow_revision'], row['mean_score'], row['scored']) for row in groups] == [(2, 80, 1), (1, 75, 3)]
    assert len({(row['provider'], row['model'], row['rubric_sha256']) for row in groups}) == 1
    with db._get_connection() as conn:
        rows = conn.execute('SELECT * FROM hosted_model_requests').fetchall()
        evaluation_ids = {row['id'] for row in conn.execute('SELECT id FROM workflow_online_evaluations')}
        task_links = {row['task_run_id']: row['execution_id'] for row in conn.execute('SELECT task_run_id,execution_id FROM workflow_step_runs')}
        jobs = conn.execute('SELECT execution_id,state,outcome FROM workflow_evaluation_jobs ORDER BY execution_id').fetchall()
    assert {tuple(job) for job in jobs} == {
        (identifier, 'DONE', 'scored' if report == 'summary alpha' else 'existing')
        for report, identifier in completed.items()
    }
    assert len(rows) == 8
    assert {row['task_id'] for row in rows} == evaluation_ids | task_links.keys()
    for row in rows:
        assert (row['organization_id'], row['department_id'], row['state'], row['charged_micros']) == (ORG, DEPT, 'SETTLED', 36)
        assert row['execution_id'] == task_links.get(row['task_id'], row['task_id'])
        usage = json.loads(row['usage_json'])
        assert (usage['input_tokens'], usage['output_tokens']) == (12, 4)
    assert db.get_department_monthly_spend(DEPT) == pytest.approx(0.000288)

"""Manual model-judged comparison of two real workflow revisions in an isolated project."""
import base64
import json
import os

from backend.dependencies import get_config_manager, get_optional_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_provider_live import BudgetedAcceptanceRuntime, provider_configuration
from poc.tests.test_direct_trace_acceptance import configure_workflow_engine
from runtime.direct_config import model_setting
from runtime.direct_pricing import request_cost_bound
from storage.runtime_settings import OrganizationRuntimeSettings
from workflows.evaluator import MAX_INPUT_TOKENS, MAX_OUTPUT_TOKENS


def test_real_paid_judge_compares_two_saved_workflow_revisions(access_lab, monkeypatch, record_property):
    provider, model, secret, rates, budget = provider_configuration('PLATFORM_LIVE_EVALUATION_ACCEPTANCE')
    judge_maximum = request_cost_bound(provider, MAX_INPUT_TOKENS, MAX_OUTPUT_TOKENS, rates)
    generation_budget = (budget - 2 * judge_maximum) / 2
    if generation_budget <= 0:
        raise ValueError('The approved acceptance budget must cover two judge reservations and two generation phases.')
    db, api, actors = access_lab
    org, department = 'atlas', 'atlas_engineering'
    manager = actors[org, 'MANAGER']
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'false')
    monkeypatch.setenv('PLATFORM_STREAM_CHAT_COMPLETIONS', 'false')
    monkeypatch.setenv('PLATFORM_MODEL_PRICING_JSON', json.dumps({
        provider: {model: {'input': rates[0], 'output': rates[1]}},
    }))
    OrganizationRuntimeSettings(db, org).save({'runtime_provider': provider, model_setting(provider): model},
        {provider: secret}, actors[org, 'ORG_ADMIN'].id)
    db.update_department(department, monthly_budget_usd=budget)
    agent = db.get_agent('atlas_engineering_agent')
    agent.runtime_provider, agent.model, agent.max_tokens = provider, model, 4096
    agent.system_prompt = 'Answer the prompt exactly, without using tools.'
    agent.allowed_tools = ['Read']
    db.save_agent(agent)
    rubric = {'output_steps': ['deliver'], 'criteria': [{
        'id': 'exact', 'instruction': 'Score 100 if the deliver output is exactly cobalt ignoring surrounding whitespace, otherwise score 0.',
        'weight': 1,
    }]}

    def definition(answer):
        return {'steps': [{'key': 'deliver', 'agent_id': agent.id, 'timeout_seconds': 120,
                           'prompt_template': f'Reply with exactly this word and nothing else: {answer}'}],
                'settings': {'online_evaluation': rubric}}

    workflow = db.create_workflow(id='live-evaluation', name='Isolated evaluation', organization_id=org,
        department_id=department, is_active=True, definition_json=json.dumps(definition('amber')))
    runtime = BudgetedAcceptanceRuntime(generation_budget)
    bus = EventBus()
    configure_runtime(runtime, db, api.app.dependency_overrides[get_config_manager](), EventService(db, bus), bus)
    configure_workflow_engine(db, runtime, api.app)
    api.app.dependency_overrides[get_optional_runtime_adapter] = lambda: runtime
    auth = headers(manager, department=department)
    workflow_path = f'/api/v1/workflows/{workflow.id}'
    evaluation_path = workflow_path + '/online-evaluations'
    workflow_costs = []

    def execute(expected):
        response = api.post(workflow_path + '/execute?use_queue=false', headers=auth, json={})
        assert response.status_code == 200 and response.json()['status'] == 'COMPLETED'
        detail = api.get(f'/api/v1/workflows/executions/{response.json()["id"]}', headers=auth).json()
        step, = detail['step_runs']
        assert step['output_data'].strip() == expected
        assert not any(event.get('type') == 'tool_started' for event in step['events'])
        assert detail['cost_summary']['complete'] is True
        cost = detail['cost_summary']['known_cost_usd']
        assert 0 < cost <= generation_budget
        workflow_costs.append(cost)
        return response.json()['id']

    try:
        first_id = execute('amber')
        updated = api.put(workflow_path, headers=auth, json={
            'definition_json': json.dumps(definition('cobalt')), 'expected_revision': workflow.revision,
        })
        assert updated.status_code == 200
        next_revision = updated.json()['revision']
        assert next_revision == workflow.revision + 1
        second_id = execute('cobalt')
        assert first_id != second_id
        request = {'revisions': [workflow.revision, next_revision]}
        sampled = api.post(evaluation_path, headers=auth, json=request)
        assert sampled.status_code == 200
        assert sampled.json() == {'scored': 2, 'existing': 0, 'failed': 0, 'ineligible': 0}
        repeated = api.post(evaluation_path, headers=auth, json=request)
        assert repeated.status_code == 200
        assert repeated.json() == {'scored': 0, 'existing': 2, 'failed': 0, 'ineligible': 0}
        comparison = api.get(evaluation_path, headers=headers(actors[org, 'MEMBER'], department=department))
        assert comparison.status_code == 200
        groups = comparison.json()['groups']
        assert {group['workflow_revision']: group['mean_score'] for group in groups} == {
            workflow.revision: 0, next_revision: 100,
        }
        assert all(group['scored'] == 1 and group['provider'] == provider and group['model'] == model for group in groups)
        assert len({group['rubric_sha256'] for group in groups}) == 1
        with db._get_connection() as connection:
            grades = connection.execute('SELECT execution_id,workflow_revision,score FROM workflow_online_evaluations')
            assert {tuple(row) for row in grades} == {(first_id, workflow.revision, 0), (second_id, next_revision, 100)}
            charges = connection.execute('SELECT task_id,execution_id,state,charged_micros,reserved_micros FROM hosted_model_requests').fetchall()
        assert len(charges) == 4 and all(row['state'] == 'SETTLED' and
            0 < row['charged_micros'] <= row['reserved_micros'] for row in charges)
        judge_charges = [row for row in charges if row['task_id'] == row['execution_id']]
        assert len(judge_charges) == 2
        judge_cost = sum(row['charged_micros'] / 1_000_000 for row in judge_charges)
        assert sum(workflow_costs) + judge_cost <= budget
        record_property('provider', provider)
        record_property('model', model)
        record_property('first_score', 0)
        record_property('second_score', 100)
        record_property('total_estimated_cost_usd', sum(workflow_costs) + judge_cost)
    finally:
        runtime.shutdown()

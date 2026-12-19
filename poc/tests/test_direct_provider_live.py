"""Manual-only acceptance against an explicitly funded isolated model project."""
import base64
import json
import math
import os
from pathlib import Path
import time

import pytest

from backend.dependencies import get_config_manager, get_runtime_adapter, get_optional_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import configure_workflow_engine, frames
from runtime.direct_config import validate_model
from runtime.direct_reasoning import anthropic_thinking, openai_reasoning_model
from runtime.models import TaskStatus
from runtime.tenant_workspace import tenant_workspace
from runtime_adapter import ClaudeCodeRuntimeAdapter
from storage.runtime_settings import OrganizationRuntimeSettings


class BudgetedAcceptanceRuntime(ClaudeCodeRuntimeAdapter):
    """Keep the production provider transport and bound each acceptance phase."""

    def __init__(self, phase_budget):
        super().__init__()
        self.phase_budget = phase_budget

    def _build_claude_command(self, *args, **kwargs):
        command = super()._build_claude_command(*args, **kwargs)
        assert command[1:3] == ['-m', 'runtime.direct_worker']
        assert '--max-budget-usd' not in command
        if kwargs.get('playground'):
            # The tool-free judge attaches its own durable reserved budget.
            return command
        return [*command, '--max-budget-usd', str(self.phase_budget)]


def provider_configuration(gate='PLATFORM_LIVE_MODEL_ACCEPTANCE'):
    if os.getenv(gate) != 'isolated-provider-project':
        pytest.skip('Requires explicit authorization for an isolated paid provider project.')
    prefix = 'PLATFORM_LIVE_MODEL_'
    names = ('PROVIDER', 'ID', 'KEY_FILE', 'INPUT_USD_PER_MILLION',
             'OUTPUT_USD_PER_MILLION', 'TOTAL_BUDGET_USD')
    if any(not os.getenv(prefix + name) for name in names):
        pytest.fail('Provide the explicit provider, model, key file, token prices and total budget.')
    provider, model, key_file, input_rate, output_rate, budget = (os.environ[prefix + name] for name in names)
    if provider not in ('direct_anthropic', 'direct_openai'):
        pytest.fail('This acceptance supports Direct Anthropic or OpenAI only.')
    model = validate_model(model)
    if provider == 'direct_anthropic' and not anthropic_thinking(model, 4096):
        pytest.fail('Select an Anthropic model with supported thinking configuration.')
    if provider == 'direct_openai' and openai_reasoning_model(model):
        pytest.fail('Select a Chat Completions model to verify the streaming transport.')
    rates = [float(input_rate), float(output_rate)]
    budget = float(budget)
    if any(not math.isfinite(amount) or amount <= 0 for amount in [*rates, budget]):
        pytest.fail('Positive finite token prices and an explicit total budget are required.')
    secret = Path(key_file).read_text(encoding='utf-8').strip()
    if not secret or any(character.isspace() for character in secret):
        pytest.fail('The isolated key file must contain exactly one credential.')
    return provider, model, secret, rates, budget


def _wait_for_chat(db, task_id, target):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        task = db.get_task_run(task_id)
        assert task.status not in (TaskStatus.FAILED, TaskStatus.CANCELLED), task.error
        if task.status == target and db.has_chat_message_for_task(
                task.agent_id, task_id, 'ASSISTANT', content=task.result):
            return task
        time.sleep(0.2)
    pytest.fail('The paid provider session did not settle within the phase deadline.')


def test_real_direct_workflow_and_same_session_resume(access_lab, monkeypatch, record_property):
    provider, model, secret, rates, budget = provider_configuration()
    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    org, department = operator.organization_id, 'atlas_engineering'
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'true')
    monkeypatch.setenv('PLATFORM_STREAM_CHAT_COMPLETIONS', 'true')
    monkeypatch.setenv('PLATFORM_MODEL_PRICING_JSON', json.dumps({
        provider: {model: {'input': rates[0], 'output': rates[1]}},
    }))
    OrganizationRuntimeSettings(db, org).save({'runtime_provider': provider}, {provider: secret}, operator.id)
    agent = db.get_agent('atlas_engineering_agent')
    agent.runtime_provider, agent.model, agent.max_tokens = provider, model, 4096
    agent.system_prompt = 'Follow the instructions using only the explicitly allowed tools.'
    agent.allowed_tools = ['Read', 'Edit']
    db.save_agent(agent)
    document = tenant_workspace(org, department, create=True) / 'notes.txt'
    document.write_text('acceptance-before\n', encoding='utf-8')
    workflow = db.create_workflow(id='live-provider-acceptance', name='Live provider acceptance',
        organization_id=org, department_id=department, is_active=True, definition_json=json.dumps({'steps': [{
            'key': 'edit', 'agent_id': agent.id, 'timeout_seconds': 180,
            'prompt_template': ('Use Read on notes.txt. Reason about the exact replacement, then use Edit '
                                'to replace acceptance-before with acceptance-after. Return a brief confirmation.'),
        }]}))
    runtime = BudgetedAcceptanceRuntime(budget / 3)
    bus = EventBus()
    configure_runtime(runtime, db, api.app.dependency_overrides[get_config_manager](), EventService(db, bus), bus)
    configure_workflow_engine(db, runtime, api.app)
    api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
    api.app.dependency_overrides[get_optional_runtime_adapter] = lambda: runtime
    auth = headers(operator, department=department)
    try:
        execution = api.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false', json={}, headers=auth)
        assert execution.status_code == 200 and execution.json()['status'] == 'COMPLETED'
        detail = api.get(f'/api/v1/workflows/executions/{execution.json()["id"]}', headers=auth).json()
        step, = detail['step_runs']
        task_id = step['task_run_id']
        assert document.read_text(encoding='utf-8') == 'acceptance-after\n'
        with api.stream('GET', f'/api/v1/tasks/{task_id}/events', headers=auth) as response:
            assert response.status_code == 200
            replay = [data for _, _, data in frames(response)]
        started = [data for data in replay if data.get('type') == 'tool_started']
        finished = [data for data in replay if data.get('type') == 'tool_finished']
        assert [event['name'] for event in started] == ['Read', 'Edit']
        assert [event['name'] for event in finished] == ['Read', 'Edit']
        assert [event['tool_call_id'] for event in started] == [event['tool_call_id'] for event in finished]
        assert '-acceptance-before' in finished[1]['diff']['patch']
        assert '+acceptance-after' in finished[1]['diff']['patch']
        assert any(event.get('type') == 'assistant_preview' for event in replay)
        if provider == 'direct_anthropic':
            assert any(event.get('type') == 'reasoning_summary' and event.get('status') == 'available'
                       for event in replay), 'The actual model did not return a visible thinking summary.'
        cost = detail['cost_summary']
        assert cost['complete'] is True and 0 < cost['known_cost_usd'] <= budget / 3
        assert step['input_tokens'] > 0 and step['output_tokens'] > 0

        agent.allowed_tools = ['AskUserQuestion']
        db.save_agent(agent)
        route = f'/api/v1/chat/{agent.id}'
        session = api.post(route + '/sessions', json={'title': 'Isolated acceptance'}, headers=auth)
        assert session.status_code == 200
        conversation_id = session.json()['session']['id']
        first = api.post(route + '/messages', headers=auth, json={
            'conversation_id': conversation_id,
            'content': 'Use AskUserQuestion to ask which color to select. Wait for my answer.',
        })
        assert first.status_code == 200
        paused = _wait_for_chat(db, first.json()['task_id'], TaskStatus.WAITING_INPUT)
        assert paused.session_id and paused.session_id.startswith('api_')
        resumed = api.post(route + '/messages', headers=auth, json={
            'conversation_id': conversation_id, 'content': 'Select cobalt. Confirm in one short sentence.',
        })
        assert resumed.status_code == 200 and resumed.json()['task_id'] == paused.run_id
        done = _wait_for_chat(db, paused.run_id, TaskStatus.COMPLETED)
        assert done.session_id == paused.session_id and 'cobalt' in done.result.lower()
        assert db.get_conversation(conversation_id)['runtime_session_id'] == done.session_id
        assert done.input_tokens > 0 and done.output_tokens > 0
        chat_usage = next(event for event in reversed(done.events) if event.get('type') == 'usage')
        session_cost = chat_usage['session_cost_summary']
        assert session_cost['complete'] is True
        assert session_cost['calls'] >= 2 and 0 < session_cost['known_cost_usd'] <= 2 * budget / 3
        assert cost['known_cost_usd'] + session_cost['known_cost_usd'] <= budget
        record_property('provider', provider)
        record_property('model', model)
        record_property('workflow_estimated_cost_usd', cost['known_cost_usd'])
        record_property('session_estimated_cost_usd', session_cost['known_cost_usd'])
    finally:
        runtime.shutdown()

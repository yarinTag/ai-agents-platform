"""Exercise workflow trace replay in Chromium against an isolated real API."""
import json
import os
from pathlib import Path
import subprocess
from threading import Event

import httpx
import pytest
from fastapi import HTTPException, Request, Response
from starlette.middleware.cors import CORSMiddleware

from backend.dependencies import get_config_manager, get_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from runtime.models import TaskStatus
from runtime.tenant_workspace import tenant_workspace
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_direct_provider, listen_on_loopback, register_provider, start_workflow,
)
from poc.tests.test_workflow_active_stop import held_stop_response


def test_chromium_recovers_workflow_trace_during_direct_run(access_lab, monkeypatch):
    origin = os.getenv('WORKFLOW_TRACE_DASHBOARD_ORIGIN')
    if not origin or not os.getenv('WORKFLOW_TRACE_PLAYWRIGHT_MODULE'):
        pytest.skip('Requires a disposable dashboard build and Playwright Chromium.')
    assert origin.startswith('http://127.0.0.1:') and origin.rsplit(':', 1)[1].isdigit()

    db, api, actors = access_lab
    organization, department = 'atlas', 'atlas_engineering'
    operator = actors[organization, 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    agent.model = 'default'
    db.save_agent(agent)
    config = api.app.dependency_overrides[get_config_manager]()
    auth = headers(operator, department=department)
    document = tenant_workspace(organization, department, create=True) / 'notes.txt'
    suffix = ('x' * 100 + '\n') * 340 + 'browser-output-final-page\npassword=fixture-private-password\n'
    document.write_text('מצב לפני\n' + suffix, encoding='utf-8')
    thinking, read, edit, finish = Event(), Event(), Event(), Event()
    gates = {'thinking': thinking, 'read': read, 'edit': edit, 'finish': finish}
    observed = []
    task_id = None
    stop_provider = Event()
    stop_requests = []
    stopped_processes = []

    def hold_stop(messages):
        stop_requests.append(messages)
        assert len(stop_requests) == 1
        return held_stop_response(stop_provider)

    register_provider(api.app, [thinking, edit, finish], observed, read, after_replay=hold_stop,
                      final_text='הקובץ עודכן.\n\n```python\nprint("hello")\n```')
    db.create_workflow_execution('row-cancel', 'atlas_engineering_workflow', 'MANUAL',
                                 department_id=department, status='QUEUED')
    stop_workflow = db.create_workflow(id='browser-active-stop', name='Browser active stop',
        organization_id=organization, department_id=department, is_active=True, definition_json=json.dumps({'steps': [
            {'key': 'running', 'agent_id': agent.id, 'prompt_template': 'Wait for stop.', 'timeout_seconds': 45},
            {'key': 'later', 'agent_id': agent.id, 'prompt_template': 'Do not run.', 'depends_on': ['running']},
        ]}))
    author = actors[organization, 'ORG_ADMIN']
    retry_workflow = db.create_workflow(id='attempt-editor', name='Retry editor', organization_id=organization,
        department_id=department, definition_json=json.dumps({'steps': [
            {'key': 'analyze', 'name': 'Analyze', 'agent_id': agent.id, 'prompt_template': 'Analyze the input.'},
            {'key': 'approval', 'name': 'Approval', 'agent_id': agent.id, 'depends_on': ['analyze'],
             'params': {'dag_approval': {'mode': 'CONTINUATION'}}},
        ]}))
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_key = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                    serialization.NoEncryption()).decode()
    monkeypatch.setenv('PLATFORM_GITHUB_APP_PRIVATE_PROFILES', json.dumps({organization: {'script-browser-fixture': {
        'app_id': 71, 'installation_id': 81, 'private_key': private_key, 'repositories': {'team/browser-fixture': 901},
    }}}))
    db.save_mcp_connector({'id': 'script-browser-fixture', 'name': 'Script browser fixture',
        'organization_id': organization, 'provider': 'github', 'status': 'CONNECTED',
        'configuration': {'github_auth_mode': 'app', 'allowed_repos': ['team/browser-fixture']}})
    db.grant_department_mcp_access(department, 'script-browser-fixture', ['clone_repository', 'run_repository_script'],
                                  organization_id=organization)
    script_retry_workflow = db.create_workflow(id='script-attempt-editor', name='Script retry editor',
        organization_id=organization, department_id=department, definition_json=json.dumps({'steps': [
            {'key': 'verify', 'name': 'Verify', 'type': 'script.run', 'agent_id': agent.id, 'depends_on': ['checkout'],
             'params': {'checkout_sources': {'step': 'checkout', 'repository': 'app'},
                        'script': {'interpreter': 'python', 'path': 'verify.py'}}},
            {'key': 'checkout', 'name': 'Checkout', 'type': 'git.clone', 'agent_id': agent.id,
             'params': {'repos': [{'alias': 'app', 'connector_id': 'script-browser-fixture',
                                  'repository': 'team/browser-fixture', 'ref': 'main'}]}},
        ]}))

    @api.app.post('/fixture-provider/browser-release/{stage}')
    def release(stage: str, request: Request, execution_id: str | None = None):
        if request.headers.get('authorization') != auth['Authorization']:
            raise HTTPException(404)
        if stage in ('history', 'replace-history') and task_id:
            task = db.get_task_run(task_id)
            assert task.status == TaskStatus.COMPLETED
            if stage == 'history':
                task.events.extend({'type': 'assistant_note', 'text': f'Archive checkpoint {index}'}
                                   for index in range(1, 556))
            else:
                event, = (event for event in task.events if event.get('text') == 'Archive checkpoint 55')
                event['text'] = 'Archive replacement 55'
            db.save_task_run(task)
        elif stage in gates:
            gates[stage].set()
        elif stage == 'capture-stop' and execution_id:
            execution = db.get_workflow_execution(execution_id)
            assert execution.workflow_id == stop_workflow.id and execution.status == 'RUNNING'
            with db._get_connection() as conn:
                row, = conn.execute('SELECT task_run_id FROM workflow_step_runs WHERE execution_id=?', (execution_id,))
            process = runtime._processes[row['task_run_id']]
            sandbox = Path(execution.sandbox_path)
            assert process.poll() is None and sandbox.is_dir()
            stopped_processes.append((execution_id, process, sandbox))
        else:
            raise HTTPException(404)
        return Response(status_code=204)

    cors = CORSMiddleware(api.app, allow_origins=[origin], allow_methods=['GET'], allow_headers=['*'])
    with listen_on_loopback(cors) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
        try:
            with httpx.Client(base_url=endpoint, timeout=12, trust_env=False) as client:
                execution, _, task_id = start_workflow(client, db, runtime, api.app, agent, auth)
            helper = Path(__file__).resolve().parents[1] / 'dashboard/tests/workflowTrace.browser.cjs'
            result = subprocess.run(['node', str(helper)], input=json.dumps({
                'appOrigin': origin, 'apiOrigin': endpoint, 'token': auth['Authorization'].removeprefix('Bearer '),
                'gateUrl': endpoint + '/fixture-provider/browser-release',
                'path': '/workflows/trace-acceptance/logs?execution=' + execution.rsplit('/', 1)[1],
                'stopWorkflowId': stop_workflow.id,
                'retryWorkflowId': retry_workflow.id, 'authorToken': headers(author)['Authorization'].removeprefix('Bearer '),
                'scriptRetryWorkflowId': script_retry_workflow.id,
            }), capture_output=True, text=True, encoding='utf-8', timeout=60, check=False)
            assert result.returncode == 0, result.stderr
            assert len(observed) == 3
            assert db.get_task_run(task_id).status == TaskStatus.COMPLETED
            assert document.read_text(encoding='utf-8') == 'מצב אחרי\n' + suffix
            assert db.get_workflow_execution('row-cancel').status == 'CANCELLED'
            (stopped_id, process, sandbox), = stopped_processes
            assert db.get_workflow_execution(stopped_id).status == 'CANCELLED'
            assert process.poll() is not None and not sandbox.exists()
            assert len(stop_requests) == 1 and not stop_provider.is_set()
            saved = db.get_workflow(retry_workflow.id)
            first_step = json.loads(saved.definition_json)['steps'][0]
            assert saved.revision == retry_workflow.revision + 1
            assert (first_step['max_retries'], first_step['retry_backoff_seconds'], first_step['allow_failure']) == (2, 12, True)
            saved_script = db.get_workflow(script_retry_workflow.id)
            script = json.loads(saved_script.definition_json)['steps'][0]
            assert saved_script.revision == script_retry_workflow.revision + 1
            assert (script['max_retries'], script['retry_backoff_seconds'], script['allow_failure']) == (2, 12, True)
            assert script['type'] == 'script.run'
            assert script['params']['script']['path'] == 'verify.py'
            assert script['params']['checkout_sources'] == {'step': 'checkout', 'repository': 'app'}
        finally:
            stop_provider.set()
            for gate in gates.values():
                gate.set()

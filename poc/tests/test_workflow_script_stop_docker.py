"""Cancel an executing repository script and verify its Docker cleanup receipt."""
import json
from pathlib import Path
from time import monotonic, sleep

import httpx

from backend.dependencies import get_workflow_engine
from integrations.repo_workspace import load_workspace
from runtime.models import TaskStatus
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import frames, listen_on_loopback, through
from poc.tests.test_repo_cache import git
from poc.tests.test_workflow_script_docker import REPOSITORY, _commit, _use_local_origin, docker_image
from workflows.engine import WorkflowEngine
from workflows.repo_sandbox import _docker
from workflows.sandbox import SandboxManager


def _running_script(db, client, path, auth):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        response = client.get(path, headers=auth)
        assert response.status_code == 200 and response.json()['status'] in ('QUEUED', 'RUNNING'), response.text
        for step in response.json()['step_runs']:
            workspace = load_workspace(db, step['task_run_id'])
            if workspace and _docker(['exec', workspace['container'], 'test', '-f', '/tmp/script-started']).returncode == 0:
                return step['task_run_id'], workspace
        sleep(0.2)
    raise AssertionError('The repository script did not reach its running marker.')


def test_active_stop_removes_script_container_and_keeps_successor_unadmitted(docker_image, access_lab, tmp_path, monkeypatch):
    source = tmp_path / 'origin'
    git(tmp_path, 'init', '--template=', '--initial-branch=main', str(source))
    (source / 'hold.py').write_text(
        'from pathlib import Path\nfrom time import sleep\nPath("/tmp/script-started").touch()\nsleep(90)\n', encoding='utf-8',
    )
    _commit(source, 'Hold repository script until cancellation')
    _use_local_origin(tmp_path, monkeypatch, source)
    db, api, actors = access_lab
    actor, department = actors['atlas', 'ORG_ADMIN'], 'atlas_engineering'
    connector = 'script-stop-fixture'
    db.save_mcp_connector({'id': connector, 'name': 'Local source', 'organization_id': actor.organization_id,
        'provider': 'github', 'status': 'CONNECTED',
        'configuration': {'token': 'unused-local-fixture', 'allowed_repos': [REPOSITORY]}})
    db.grant_department_mcp_access(department, connector, ['clone_repository', 'run_repository_script'],
                                  organization_id=actor.organization_id)
    params = {'workspace': {'connector_id': connector, 'repository': REPOSITORY, 'ref': 'main', 'mode': 'read'},
              'script': {'interpreter': 'python', 'path': 'hold.py'}}
    definition = {'steps': [
        {'key': 'hold', 'type': 'script.run', 'agent_id': 'atlas_engineering_agent', 'timeout_seconds': 45, 'params': params},
        {'key': 'later', 'type': 'script.run', 'agent_id': 'atlas_engineering_agent', 'depends_on': ['hold'], 'params': params},
    ]}
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True, definition_json=json.dumps(definition))
    sandbox = SandboxManager(str(tmp_path / 'dag-sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    api.app.dependency_overrides[get_workflow_engine] = lambda: engine
    auth = headers(actor, department=department)

    with listen_on_loopback(api.app) as endpoint, httpx.Client(base_url=endpoint, timeout=16, trust_env=False) as client:
        started = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false&background=true', json={}, headers=auth)
        assert started.status_code == 200, started.text
        path = f"/api/v1/workflows/executions/{started.json()['id']}"
        task_id, workspace = _running_script(db, client, path, auth)
        assert workspace['image'] == docker_image and Path(workspace['root']).is_dir()
        cancelled = client.post(path + '/cancel', headers=auth)
        assert cancelled.status_code == 202 and cancelled.json()['status'] == 'CANCELLING'
        with client.stream('GET', path + '/stream', headers=auth) as activity:
            assert activity.status_code == 200
            through(frames(activity), lambda frame: frame[2].get('active') is False)
        detail = client.get(path, headers=auth).json()
        assert detail['status'] == 'CANCELLED', detail
        steps = {row['step_key']: row for row in detail['step_runs']}
        assert steps['hold']['status'] == 'CANCELLED' and db.get_task_run(task_id).status == TaskStatus.CANCELLED
        assert steps['later']['status'] == 'CANCELLED' and steps['later']['task_run_id'] is None
        assert load_workspace(db, task_id)['state'] == 'RELEASED' and not Path(workspace['root']).exists()
        remaining = _docker(['ps', '--all', '--filter', f"name={workspace['container']}", '--format', '{{.Names}}'])
        assert remaining.returncode == 0 and workspace['container'] not in remaining.stdout.splitlines()

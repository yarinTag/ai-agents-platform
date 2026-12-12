"""Script definition, structured output and preflight checks without Docker."""
import json

import pytest

from backend.dependencies import get_workflow_engine
from integrations.tool_definitions import ToolAccessError
from poc.tests.test_access_policy import access_lab, headers
from workflows.backend_policy import preflight_backends
from workflows.branch_conditions import compile_condition, matches
from workflows.engine import WorkflowEngine
from workflows.parser import WorkflowParser, validate_workflow_definition
from workflows.sandbox import SandboxManager
from workflows.script_runner import decode_script_result


def _definition(**script):
    return {'name': 'Deterministic verification', 'settings': {'execution_backend': 'claude_code'}, 'steps': [
        {'key': 'verify', 'type': 'script.run', 'agent_id': 'atlas_engineering_agent', 'params': {
            'workspace': {'connector_id': 'script-repo', 'repository': 'team/project', 'mode': 'read'},
            'script': {'interpreter': 'python', 'path': 'tools/check.py', 'success_exit_codes': [0, 1], **script}}},
        {'key': 'report', 'depends_on': ['verify'], 'condition': 'outputs.verify.exit_code == 1'}]}


def test_workflow_script_round_trips_and_bypasses_model_backend(monkeypatch):
    raw = _definition()
    raw['steps'].pop()
    validate_workflow_definition(raw)
    parsed = WorkflowParser.from_yaml(WorkflowParser.from_dict(raw).to_yaml())
    assert parsed.steps[0].type == 'script.run'
    assert parsed.steps[0].params == raw['steps'][0]['params']
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', 'sandbox-test@sha256:' + '0' * 64)
    monkeypatch.delenv('PLATFORM_ENABLE_CLAUDE_SDK', raising=False)
    preflight_backends(parsed)
    with pytest.raises(ValueError, match='unavailable in Playground'):
        preflight_backends(parsed, playground=True)


@pytest.mark.parametrize('options', [{'path': '../secret.py'}, {'path': '/tmp/script.py'}, {'path': '.git/hooks/run'},
                                     {'interpreter': 'powershell'}, {'success_exit_codes': [True]},
                                     {'args': ['bad\x00arg']}])
def test_workflow_script_rejects_invalid_definition(options):
    with pytest.raises(ValueError):
        validate_workflow_definition(_definition(**options))


def test_workflow_script_decodes_result_for_typed_branch():
    result, output = decode_script_result(b'{"exit_code":1,"data":{"verified":false,"token":"secret"}}')
    assert result == {'exit_code': 1, 'data': {'verified': False, 'token': '[REDACTED]'}}
    expression = compile_condition('outputs.verify.exit_code == 1 and not outputs.verify.data.verified', {'verify'})
    assert matches(expression, {}, {'verify': output})
    for invalid in (b'{"exit_code":true,"data":{}}', b'{"exit_code":0,"data":[]}',
                    b'{"exit_code":0,"data":{"n":NaN}}', b'{"exit_code":0,"exit_code":1,"data":{}}'):
        with pytest.raises(ToolAccessError, match='bounded JSON'):
            decode_script_result(invalid)


def test_workflow_script_preflight_requires_current_workspace_grant(access_lab, tmp_path, monkeypatch):
    db, client, actors = access_lab
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', 'sandbox-test@sha256:' + '0' * 64)
    db.save_mcp_connector({'id': 'script-repo', 'name': 'Repository', 'organization_id': 'atlas',
                           'provider': 'github', 'status': 'CONNECTED',
                           'configuration': {'token': 'synthetic-unused', 'allowed_repos': ['team/project'],
                                             'department_default_tools': []}})
    definition = _definition()
    definition['steps'].pop()
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True, definition_json=json.dumps(definition))
    sandbox = SandboxManager(str(tmp_path / 'sandboxes'))
    sandbox._docker_available = False
    client.app.dependency_overrides[get_workflow_engine] = lambda: WorkflowEngine(db, sandbox_manager=sandbox)
    response = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false',
                           headers=headers(actors['atlas', 'ORG_ADMIN']))
    assert response.status_code == 403
    assert 'active grant' in response.json()['detail']
    db.grant_department_mcp_access(workflow.department_id, 'script-repo', allowed_tools=['clone_repository'],
                                   organization_id='atlas')
    response = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false',
                           headers=headers(actors['atlas', 'ORG_ADMIN']))
    assert response.status_code == 403
    assert 'run_repository_script' in response.json()['detail']
    with db._get_connection() as connection:
        assert connection.execute('SELECT COUNT(*) FROM workflow_step_runs').fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM workflow_repo_workspaces').fetchone()[0] == 0
    assert list(sandbox.base_dir.iterdir()) == []

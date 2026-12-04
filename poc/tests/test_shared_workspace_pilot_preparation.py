"""Offline packet, actual verifier processes and real SQLite/FastAPI authoring."""
import json
import subprocess
import sys

import pytest

from pilot_preparation.configuration import PilotConfiguration
from pilot_preparation.fixture import FIXED_CALCULATOR, verification_command
from pilot_preparation.packet import write_packet
from pilot_preparation.workflow import prepare_workflow
from prepare_shared_workspace_pilot import main
from workflows.parser import WorkflowParser, validate_workflow_definition
from poc.tests.test_shared_workspace_authoring_api import authoring, CONNECTOR, DEPARTMENT
from poc.tests.test_workflow_revisions import state


def configuration():
    return {'pilot_id': 'acceptance-001', 'department_id': DEPARTMENT, 'connector_id': CONNECTOR,
            'repository': 'example/repository', 'ref': 'main',
            'editor_agent_id': 'pilot-editor', 'publisher_agent_id': 'pilot-publisher'}


def verify(path):
    return subprocess.run([sys.executable, *verification_command()[1:]], cwd=path,
                          timeout=10, capture_output=True, text=True)


def test_packet_is_inactive_explicit_and_never_claims_live_acceptance(tmp_path):
    root = tmp_path / 'packet'
    report = write_packet(configuration(), root)
    assert report['preparation_status'] == 'PREPARED'
    assert report['live_acceptance_status'] == 'NOT_RUN'
    request = json.loads((root / 'create-request.json').read_text())
    assert request['initially_active'] is False and request['webhook_enabled'] is False
    definition = json.loads(request['definition_json'])
    validate_workflow_definition(definition)
    yaml_definition = WorkflowParser.from_yaml((root / 'workflow.yaml').read_text())
    assert yaml_definition.shared_workspace.repository == 'example/repository'
    assert [s.key for s in yaml_definition.steps] == ['edit', 'verify', 'approve', 'publish']
    assert yaml_definition.steps[0].params['execution_backend'] == 'claude_code'
    assert yaml_definition.steps[2].params['dag_approval']['mode'] == 'INDEPENDENT'
    assert yaml_definition.steps[3].params['shared_workspace']['approval_step'] == 'approve'
    assert all(not s.mcp_servers for s in yaml_definition.steps)
    assert not yaml_definition.triggers and not yaml_definition.metadata.get('channel_binding')
    evidence = json.loads((root / 'evidence.json').read_text())
    assert evidence['execution_ids'] == [] and evidence['platform_commit'] is None
    assert {'startup_and_version_denial', 'tool_and_network_denial', 'provider_timeout'} <= evidence['scenarios'].keys()
    assert all(s['status'] == 'NOT_RUN' and not s['evidence_refs'] for s in evidence['scenarios'].values())
    assert evidence['live_acceptance_status'] == 'NOT_RUN'


def test_trusted_verifier_observes_the_requested_edit(tmp_path):
    root = tmp_path / 'packet'
    write_packet(configuration(), root)
    fixture = root / 'fixture'
    failed = verify(fixture)
    assert failed.returncode != 0 and 'PILOT_CONTENT_MISMATCH' in failed.stderr
    (fixture / 'pilot_calculator.py').write_text(FIXED_CALCULATOR)
    passed = verify(fixture)
    assert passed.returncode == 0, passed.stderr
    assert 'Ran 1 test' in passed.stderr
    assert not (fixture / '__pycache__').exists()


@pytest.mark.parametrize('tamper', ['test', 'instructions', 'extra-file', 'executable-mode', 'symlink'])
def test_verifier_cannot_be_satisfied_by_replacing_tests_or_instructions(tmp_path, tamper):
    root = tmp_path / 'packet'
    write_packet(configuration(), root)
    fixture = root / 'fixture'
    (fixture / 'pilot_calculator.py').write_text(FIXED_CALCULATOR)
    if tamper == 'executable-mode':
        (fixture / 'pilot_calculator.py').chmod(0o700)
    elif tamper == 'symlink':
        outside = tmp_path / 'outside.py'
        outside.write_text(FIXED_CALCULATOR)
        (fixture / 'pilot_calculator.py').unlink()
        (fixture / 'pilot_calculator.py').symlink_to(outside)
    else:
        target = {'test': 'test_pilot.py', 'instructions': 'AGENTS.md', 'extra-file': 'extra.py'}[tamper]
        (fixture / target).write_text('')
    result = verify(fixture)
    assert result.returncode != 0
    assert 'PILOT_' in result.stderr


@pytest.mark.parametrize('patch', [
    {'token': 'private-config-value'}, {'repository': 'https://github.com/example/repository'},
    {'ref': '../escape'}, {'department_id': ''}, {'editor_agent_id': 1}, {'pilot_id': '../escape'},
])
def test_invalid_inputs_fail_before_creating_a_packet(tmp_path, patch):
    output = tmp_path / 'packet'
    with pytest.raises(ValueError):
        write_packet({**configuration(), **patch}, output)
    assert not output.exists()


def test_existing_packet_is_never_overwritten(tmp_path):
    output = tmp_path / 'packet'
    write_packet(configuration(), output)
    (output / 'evidence.json').write_text('preserved operator evidence')
    with pytest.raises(FileExistsError):
        write_packet(configuration(), output)
    assert (output / 'evidence.json').read_text() == 'preserved operator evidence'


def test_constructed_configuration_cannot_bypass_validation(tmp_path):
    raw = {**configuration(), 'repository': '../escape'}
    with pytest.raises(ValueError):
        write_packet(PilotConfiguration.model_construct(**raw), tmp_path / 'packet')


def test_cli_sanitizes_invalid_config_and_never_echoes_secret_values(tmp_path, capsys):
    source = tmp_path / 'private-input.json'
    source.write_text(json.dumps({**configuration(), 'token': 'private-config-value'}))
    with pytest.raises(SystemExit) as error:
        main([str(source), '--output', str(tmp_path / 'packet')])
    assert error.value.code == 1
    output = capsys.readouterr()
    assert 'PILOT_PREPARATION_FAILED' in output.err
    assert 'private-config-value' not in output.err
    assert str(source) not in output.err


def test_generated_request_uses_normal_inactive_authoring_and_current_grants(authoring):
    db, client = authoring
    definition, yaml, request = prepare_workflow(configuration())
    response = client.post('/workflows', json=request)
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved['is_active'] is False and saved['webhook_enabled'] is False
    update = client.put(f"/workflows/{saved['id']}", json={'expected_revision': 1, 'definition_yaml': yaml})
    assert update.status_code == 200, update.text
    stored = json.loads(db.get_workflow(saved['id']).definition_json)
    assert stored['shared_workspace'] == definition['shared_workspace']
    assert stored['steps'] == definition['steps']
    with db._get_connection() as conn:
        assert conn.execute('SELECT count(*) FROM workflow_executions WHERE workflow_id=?',
                            (saved['id'],)).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name='shared_run_workspaces'").fetchone()[0] == 0
    db.revoke_department_mcp_access(DEPARTMENT, CONNECTOR)
    denied = client.post('/workflows', json=request)
    assert denied.status_code == 422
    assert 'SHARED_WORKSPACE_TARGET' in denied.json()['detail']

"""Branch conditions and checkpoint continuation through real FastAPI and SQLite."""
import json
from pathlib import Path

import pytest

from poc.tests.test_access_policy import access_lab, headers
from workflows.branch_conditions import compile_condition, matches
from workflows.engine import WorkflowEngine
from workflows.parser import WorkflowParser, validate_workflow_definition
from workflows.sandbox import SandboxManager


def test_workflow_branches_evaluate_structured_ancestor_output_without_coercion():
    tree = compile_condition('outputs["verify-job"].exit_code != 0 and trigger.release == true', {'verify-job'})
    assert matches(tree, {'release': True}, {'verify-job': '{"exit_code": 2}'})
    assert not matches(tree, {'release': 1}, {'verify-job': '{"exit_code": 2}'})
    assert not matches(tree, {'release': True}, {'verify-job': 'No structured output.'})
    assert not matches(compile_condition('not (outputs.verify.count == 0)', {'verify'}), {}, {})
    assert matches(compile_condition('trigger.state == null or trigger.alternate == false', set()), {'state': None}, {})


@pytest.mark.parametrize('expression', ['outputs.verify.run()', 'outputs.verify.__class__',
                                        'outputs[trigger.name]', 'trigger.value + 1', 'outputs.later.flag == true'])
def test_workflow_branches_reject_executable_or_nonancestor_expressions(expression):
    with pytest.raises(ValueError):
        compile_condition(expression, {'verify'})


def test_workflow_branches_keep_skips_across_approval_resume(access_lab, tmp_path):
    db, client, actors = access_lab
    actor = actors['atlas', 'ORG_ADMIN']
    approvals = {'dag_approval': {'mode': 'CONTINUATION'}}
    agent_id = 'atlas_engineering_agent'
    raw = {'name': 'Conditional approval', 'steps': [
        {'key': 'decide', 'agent_id': agent_id, 'condition': 'trigger.enabled == true', 'params': approvals},
        {'key': 'rejected-arm', 'agent_id': agent_id, 'params': approvals},
        {'key': 'approved-arm', 'agent_id': agent_id, 'params': approvals},
        {'key': 'requires-rejected', 'agent_id': agent_id, 'depends_on': ['rejected-arm'], 'params': approvals},
        {'key': 'join', 'agent_id': agent_id, 'params': approvals},
    ], 'flow': [
        {'from': 'decide', 'to': 'rejected-arm', 'condition': 'outputs.decide != "Approved"'},
        {'from': 'decide', 'to': 'approved-arm', 'condition': 'outputs.decide == "Approved"'},
        {'from': 'rejected-arm', 'to': 'join', 'condition': 'true'},
        {'from': 'approved-arm', 'to': 'join', 'condition': 'true'},
    ]}
    validate_workflow_definition(raw)
    parsed = WorkflowParser.from_dict(raw)
    assert WorkflowParser.from_yaml(parsed.to_yaml()).flow == raw['flow']
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True, definition_json=json.dumps(raw))
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    run = engine.execute_workflow(workflow.id, trigger_payload={'enabled': True},
                                  user_context={'sub': actor.id, 'org_id': 'atlas'})
    approvals_path = '/api/v1/workflows/dag-approvals'
    scope = {'department_id': workflow.department_id, 'execution_id': run.id}
    for key in ('decide', 'approved-arm', 'join'):
        assert run.status == 'WAITING_APPROVAL'
        assert sandbox._docker_available is None
        assert not Path(run.sandbox_path).exists()
        rows = client.get(approvals_path, headers=headers(actor), params=scope).json()['items']
        pending, = [row for row in rows if row['status'] == 'PENDING']
        assert pending['step_key'] == key
        verdict = client.post(f"{approvals_path}/{pending['id']}/decision", headers=headers(actor),
                              params=scope, json={'approve': True})
        assert verdict.status_code == 200
        run = engine.execute_workflow(workflow.id, dag_approval_id=pending['id'])
    assert run.status == 'COMPLETED'
    assert sandbox._docker_available is None
    assert not Path(run.sandbox_path).exists()
    response = client.get(f'/api/v1/workflows/executions/{run.id}', headers=headers(actor))
    assert response.status_code == 200
    detail = response.json()
    assert len(detail['step_runs']) == 5
    rows = {row['step_key']: row for row in detail['step_runs']}
    for key in ('rejected-arm', 'requires-rejected'):
        assert rows[key]['status'] == 'SKIPPED' and rows[key]['task_run_id'] is None
        assert rows[key]['output_data'] is None
    assert rows['join']['status'] == 'COMPLETED'
    nodes = {item['key']: item for stage in detail['run_graph']['stages'] for item in stage}
    assert nodes['decide']['has_condition'] is True
    assert nodes['join']['conditional_dependencies'] == ['rejected-arm', 'approved-arm']

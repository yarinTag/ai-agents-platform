"""AI-81 definition and admission regression coverage."""
import pytest

from workflows.backend_policy import preflight_backends
from workflows.parser import WorkflowParser, validate_workflow_definition
from workflows.shared_workspace import preflight_shared_workspace


def shared_definition():
    return {
        'shared_workspace': {
            'version': 1,
            'connector_id': 'github-connector',
            'repository': 'example/repository',
            'ref': 'main',
        },
        'steps': [
            {'key': 'edit', 'params': {
                'execution_backend': 'claude_code', 'shared_workspace': {'role': 'edit'},
            }},
            {'key': 'verify', 'params': {
                'shared_workspace': {'role': 'verify', 'source_step': 'edit'},
            }},
            {'key': 'publish', 'depends_on': ['verify'], 'params': {
                'shared_workspace': {'role': 'publish'},
            }},
        ],
        'flow': [{'from': 'edit', 'to': 'verify'}],
    }


def test_air_gap_blocks_shared_direct_before_sandbox(monkeypatch):
    monkeypatch.setenv('PLATFORM_CONNECTIVITY', 'air_gapped')
    data = shared_definition()
    data['steps'][0]['params']['execution_backend'] = 'direct_api'
    with pytest.raises(ValueError, match='external services'):
        preflight_backends(WorkflowParser.from_dict(data), shared_enabled=True)


def test_shared_contract_survives_json_and_yaml_conversion():
    data = validate_workflow_definition(shared_definition())
    parsed = WorkflowParser.from_dict(data)
    restored = WorkflowParser.from_json(WorkflowParser.yaml_to_json(parsed.to_yaml()))
    assert restored.shared_workspace == parsed.shared_workspace
    assert [step.params for step in restored.steps] == [step.params for step in parsed.steps]
    validate_workflow_definition(restored.to_dict())


def test_all_verifiers_must_feed_publication():
    data = shared_definition()
    data['steps'].append({'key': 'extra', 'depends_on': ['edit'], 'params': {
        'shared_workspace': {'role': 'verify', 'source_step': 'edit'},
    }})
    with pytest.raises(ValueError, match='SHARED_WORKSPACE_DAG'):
        validate_workflow_definition(data)
    data['steps'][2]['depends_on'].append('extra')
    validate_workflow_definition(data)


@pytest.mark.parametrize(('playground', 'code'), [
    (False, 'SHARED_WORKSPACE_UNAVAILABLE'),
    (True, 'SHARED_WORKSPACE_PLAYGROUND'),
])
def test_shared_authoring_cannot_start_the_legacy_executor(playground, code):
    parsed = WorkflowParser.from_dict(shared_definition())
    with pytest.raises(ValueError, match=code):
        preflight_backends(parsed, playground=playground)


def test_role_without_root_declaration_is_rejected():
    data = shared_definition()
    del data['shared_workspace']
    with pytest.raises(ValueError, match='SHARED_WORKSPACE_SCHEMA'):
        validate_workflow_definition(data)


def test_enabling_controller_does_not_enable_shared_playground():
    parsed = WorkflowParser.from_dict(shared_definition())
    preflight_shared_workspace(parsed, enabled=True)
    with pytest.raises(ValueError, match='SHARED_WORKSPACE_PLAYGROUND'):
        preflight_shared_workspace(parsed, enabled=True, playground=True)


@pytest.mark.parametrize('location', ['step', 'edge'])
def test_shared_workspace_requires_an_unconditional_graph(location):
    data = shared_definition()
    target = data['steps'][2] if location == 'step' else data['flow'][0]
    target['condition'] = 'false'
    with pytest.raises(ValueError, match='SHARED_WORKSPACE_DAG:.*fixed unconditional workflow graph'):
        validate_workflow_definition(data)


def test_verifier_can_declare_a_bounded_argv_without_an_engine_override():
    data = shared_definition()
    verify = data['steps'][1]['params']
    verify['shared_workspace']['command'] = ['python', '-m', 'pytest', '-p', 'no:cacheprovider']
    validate_workflow_definition(data)
    verify['execution_backend'] = 'claude_code'
    with pytest.raises(ValueError, match='command verification is a server action'):
        validate_workflow_definition(data)


def test_publication_approval_must_be_independent_and_after_checks():
    data = shared_definition()
    publish = data['steps'][2]
    publish['params']['shared_workspace']['approval_step'] = 'approval'
    publish['depends_on'] = ['approval']
    approval = {'key': 'approval', 'depends_on': ['verify'], 'params': {'dag_approval': {}}}
    data['steps'].append(approval)
    validate_workflow_definition(data)
    approval['params']['dag_approval']['mode'] = 'CONTINUATION'
    with pytest.raises(ValueError, match='approval must independently follow'):
        validate_workflow_definition(data)

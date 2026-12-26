"""Generate a normal inactive authoring request with an independent approval."""
import json

from workflows.parser import WorkflowParser, validate_workflow_definition
from .configuration import PilotConfiguration
from .fixture import FIXED_CALCULATOR, verification_command


def prepare_workflow(configuration):
    config = PilotConfiguration.model_validate(configuration)
    definition = {
        'id': config.pilot_id, 'name': f'Shared workspace pilot {config.pilot_id}',
        'description': 'Disposable acceptance pilot; creation is inactive and live execution is separate.',
        'department_id': config.department_id, 'webhook_enabled': False,
        'shared_workspace': {'version': 1, 'connector_id': config.connector_id,
                             'repository': config.repository, 'ref': config.ref},
        'steps': [
            {'key': 'edit', 'name': 'Claude Code fixture edit', 'agent_id': config.editor_agent_id,
             'prompt_template': 'In this disposable repository, replace only pilot_calculator.py with these exact UTF-8 bytes:\n'
                 + FIXED_CALCULATOR + '\nDo not change tests, instructions, README or add files. Report the actual outcome.',
             'timeout_seconds': 300, 'retry_count': 0,
             'params': {'execution_backend': 'claude_code', 'shared_workspace': {'role': 'edit'}}},
            {'key': 'verify', 'name': 'Verify exact fixture revision', 'agent_id': config.editor_agent_id,
             'depends_on': ['edit'], 'params': {'shared_workspace': {
                 'role': 'verify', 'source_step': 'edit', 'command': verification_command()}}},
            {'key': 'approve', 'name': 'Independent verified-revision approval',
             'agent_id': config.publisher_agent_id, 'depends_on': ['verify'],
             'params': {'dag_approval': {'mode': 'INDEPENDENT', 'timeout_seconds': 3600,
                                        'approver_roles': ['MANAGER', 'ORG_ADMIN'], 'quorum': 1}}},
            {'key': 'publish', 'name': 'Server-owned Draft PR', 'agent_id': config.publisher_agent_id,
             'depends_on': ['approve'], 'params': {'shared_workspace': {
                 'role': 'publish', 'approval_step': 'approve'}}},
        ],
    }
    definition = validate_workflow_definition(definition)
    parsed = WorkflowParser.from_dict(definition)
    definition = validate_workflow_definition(parsed.to_dict())
    request = {'name': definition['name'], 'description': definition['description'],
               'department_id': config.department_id, 'initially_active': False,
               'webhook_enabled': False, 'definition_json': json.dumps(definition, ensure_ascii=False)}
    return definition, parsed.to_yaml(), request

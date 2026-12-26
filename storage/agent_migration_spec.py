"""Version 3: agent authority and task evidence alongside configuration/history."""
from . import configuration_migration_spec as config
from . import execution_migration_spec as history
from .configuration_migration_spec import spec


AGENT_TABLES = (
    spec('projects', 'id name description working_directory instructions skills allowed_tools '
         'created_at updated_at organization_id'),
    spec('agents', 'id name description system_prompt skills model effort repo_path github_url '
         'department avatar created_at updated_at parent_id role_type delegation_strategy '
         'allowed_child_ids allowed_tools template_id allowed_peer_ids mcp_permissions '
         'runtime_provider workflow_id organization_id department_id',
         integers='max_tokens max_concurrent_children dangerously_skip_permissions '
                  'allow_sibling_communication is_workflow_agent', reals='temperature',
         query='SELECT a.* FROM agents a LEFT JOIN departments d ON d.id=a.department_id '
               'LEFT JOIN workflows w ON w.id=a.workflow_id '
               'WHERE a.organization_id=? OR d.organization_id=? OR w.organization_id=?'),
    spec('skills', 'id name description content project_id organization_id created_at updated_at',
         integers='is_system', query='SELECT s.* FROM skills s LEFT JOIN projects p ON p.id=s.project_id '
         "LEFT JOIN access_resource_owners o ON o.resource_type='skill' AND o.resource_id=s.id "
         'WHERE s.organization_id=? OR p.organization_id=? OR o.organization_id=?'),
    spec('mcp_agent_permissions', 'id agent_id connector_id tool_id created_at',
         query='SELECT p.* FROM mcp_agent_permissions p LEFT JOIN agents a ON a.id=p.agent_id '
               'LEFT JOIN mcp_connectors c ON c.id=p.connector_id '
               'WHERE a.organization_id=? OR c.organization_id=?'),
    spec('task_runs', 'run_id agent_id project_id prompt status created_at started_at ended_at '
         'result error events parent_task_id root_task_id assigned_by session_id dependencies '
         'structured_result acceptance_criteria cost_source model organization_id',
         integers='exit_code retry_count input_tokens output_tokens cache_read_tokens cache_write_tokens',
         reals='cost_usd', keys=('run_id',),
         query='SELECT t.* FROM task_runs t LEFT JOIN agents a ON a.id=t.agent_id '
               'LEFT JOIN projects p ON p.id=t.project_id '
               'WHERE t.organization_id=? OR a.organization_id=? OR p.organization_id=?'),
    spec('mcp_tool_calls', 'id connector_id tool_id agent_id task_id run_id status arguments '
         'result error started_at completed_at',
         query='SELECT c.* FROM mcp_tool_calls c LEFT JOIN agents a ON a.id=c.agent_id '
               'LEFT JOIN mcp_connectors m ON m.id=c.connector_id '
               'LEFT JOIN task_runs t ON t.run_id=c.task_id '
               'WHERE a.organization_id=? OR m.organization_id=? OR t.organization_id=?'),
    spec('access_resource_owners', 'resource_type resource_id organization_id',
         keys=('resource_type', 'resource_id')),
    spec('agent_templates', 'id name description role system_prompt model skills tools '
         'suggested_children category created_at updated_at',
         query='SELECT t.* FROM agent_templates t JOIN access_resource_owners o '
               "ON o.resource_type='template' AND o.resource_id=t.id WHERE o.organization_id=?"),
)
TABLES = (*config.TABLES, *AGENT_TABLES, *history.HISTORY_TABLES)
REFERENCES = {**history.REFERENCES,
    'agents': (('department_id', 'departments', 'id'), ('parent_id', 'agents', 'id'),
               ('workflow_id', 'workflows', 'id')),
    'skills': (('project_id', 'projects', 'id'),),
    'mcp_agent_permissions': (('agent_id', 'agents', 'id'), ('connector_id', 'mcp_connectors', 'id')),
    'task_runs': (('agent_id', 'agents', 'id'), ('project_id', 'projects', 'id')),
    'mcp_tool_calls': (('agent_id', 'agents', 'id'), ('connector_id', 'mcp_connectors', 'id')),
}
# Historical task/session/tool identifiers may outlive records. They remain raw
# evidence, not fabricated foreign keys or permission to rehydrate old sessions.
REQUIRED = {**history.REQUIRED,
    'projects': 'id name working_directory organization_id',
    'agents': 'id name system_prompt organization_id',
    'skills': 'id name content organization_id is_system',
    'mcp_agent_permissions': 'id agent_id connector_id',
    'task_runs': 'run_id agent_id prompt status created_at organization_id',
    'mcp_tool_calls': 'id connector_id tool_id agent_id status started_at',
    'access_resource_owners': 'resource_type resource_id organization_id',
    'agent_templates': 'id name role system_prompt',
}
UNIQUES = {**history.UNIQUES,
    **{name: (('id',),) for name in ('projects', 'agents', 'skills',
                                    'mcp_agent_permissions', 'mcp_tool_calls', 'agent_templates')},
    'task_runs': (('run_id',),),
    'access_resource_owners': (('resource_type', 'resource_id'),),
}
CHECKS = {**history.CHECKS,
    'agents': ('dangerously_skip_permissions IN (0,1)', 'allow_sibling_communication IN (0,1)',
               'is_workflow_agent IN (0,1)'),
    'skills': ('is_system IN (0,1)',),
}


def schema_document():
    return {'format_version': 3, 'tables': [(t.name, t.columns, t.keys) for t in TABLES],
            'references': REFERENCES, 'required': REQUIRED, 'unique': UNIQUES, 'checks': CHECKS,
            'recovery_policy': 'archive_only_execution_and_task_holds_v1',
            'extra_indexes': 'live_terminal_approval_and_exact_channel_identity_v1'}

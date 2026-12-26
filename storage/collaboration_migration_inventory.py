"""Fixed session, memory, schedule and collaboration inventory for v4."""


def add_tables(inventory):
    add = inventory.add
    add('task_read_contexts', 'task_id context_json', keys=('task_id',),
        anchors=(('task_id', 'task_runs', 'run_id'),))
    add('cron_jobs', 'id name description cron_expression agent_id project_id prompt input_data '
        'concurrency_policy misfire_policy timezone last_run_at last_run_id last_status next_run_at '
        'created_at updated_at', integers='enabled',
        anchors=(('agent_id', 'agents', 'id'), ('project_id', 'projects', 'id'),
                 ('last_run_id', 'task_runs', 'run_id')))
    add('agent_interactions', 'id task_id requester_agent_id target_approver_id interaction_type '
        'title content context_data status resolution_response resolved_by created_at resolved_at',
        anchors=(('task_id', 'task_runs', 'run_id'), ('requester_agent_id', 'agents', 'id')))
    add('agent_conversations', 'id agent_id project_id title claude_session_id runtime_session_id '
        'task_id supervisor_session_id status created_at updated_at channel_key',
        anchors=(('agent_id', 'agents', 'id'), ('project_id', 'projects', 'id'),
                 ('task_id', 'task_runs', 'run_id')))
    add('chat_messages', 'id conversation_id agent_id task_id sender_type message_type content metadata created_at',
        anchors=(('conversation_id', 'agent_conversations', 'id'), ('agent_id', 'agents', 'id'),
                 ('task_id', 'task_runs', 'run_id')))
    add('project_memories', 'id project_id category title content tags author_agent_id created_at '
        'updated_at source_task_id source_run_id', reals='confidence', integers='quarantined revision',
        anchors=(('project_id', 'projects', 'id'), ('author_agent_id', 'agents', 'id'),
                 ('source_task_id', 'task_runs', 'run_id')))
    add('war_room_sessions', 'id title topic project_id moderator_agent_id participant_agent_ids '
        'status synthesized_plan created_at updated_at',
        anchors=(('project_id', 'projects', 'id'), ('moderator_agent_id', 'agents', 'id')))
    add('war_room_messages', 'id session_id agent_id message_type content created_at', integers='round_number',
        anchors=(('session_id', 'war_room_sessions', 'id'), ('agent_id', 'agents', 'id')))
    add('agent_messages', 'id from_agent_id to_agent_id task_id run_id parent_message_id '
        'message_type content status metadata channel_key created_at responded_at',
        anchors=(('from_agent_id', 'agents', 'id'), ('to_agent_id', 'agents', 'id'),
                 ('task_id', 'task_runs', 'run_id')))
    add('super_agent_configs', 'agent_id project_id require_human_approval_for created_at updated_at',
        integers='can_answer_questions can_delegate can_create_subtasks can_use_mcp '
                 'can_make_project_decisions can_modify_files can_execute_commands', keys=('agent_id',),
        anchors=(('agent_id', 'agents', 'id'), ('project_id', 'projects', 'id')))
    add('agent_teams', 'id name manager_agent_id project_id description status created_at updated_at',
        anchors=(('manager_agent_id', 'agents', 'id'), ('project_id', 'projects', 'id')))
    add('team_members', 'team_id agent_id role_in_team joined_at', keys=('team_id', 'agent_id'),
        anchors=(('team_id', 'agent_teams', 'id'), ('agent_id', 'agents', 'id')))


REFERENCES = {
    'task_read_contexts': (('task_id', 'task_runs', 'run_id'),),
    'cron_jobs': (('agent_id', 'agents', 'id'), ('project_id', 'projects', 'id')),
    'agent_interactions': (('task_id', 'task_runs', 'run_id'), ('requester_agent_id', 'agents', 'id')),
    'agent_conversations': (('agent_id', 'agents', 'id'), ('project_id', 'projects', 'id')),
    'chat_messages': (('conversation_id', 'agent_conversations', 'id'), ('agent_id', 'agents', 'id')),
    'project_memories': (('project_id', 'projects', 'id'),),
    'war_room_sessions': (('project_id', 'projects', 'id'), ('moderator_agent_id', 'agents', 'id')),
    'war_room_messages': (('session_id', 'war_room_sessions', 'id'), ('agent_id', 'agents', 'id')),
    'agent_messages': (('to_agent_id', 'agents', 'id'),),
    'super_agent_configs': (('agent_id', 'agents', 'id'), ('project_id', 'projects', 'id')),
    'agent_teams': (('manager_agent_id', 'agents', 'id'), ('project_id', 'projects', 'id')),
    'team_members': (('team_id', 'agent_teams', 'id'), ('agent_id', 'agents', 'id')),
}
REQUIRED = {
    'task_read_contexts': 'task_id context_json',
    'cron_jobs': 'id name cron_expression agent_id prompt next_run_at',
    'agent_interactions': 'id task_id requester_agent_id target_approver_id interaction_type title content',
    'agent_conversations': 'id agent_id',
    'chat_messages': 'id conversation_id agent_id sender_type message_type content',
    'project_memories': 'id project_id category title content quarantined revision',
    'war_room_sessions': 'id title topic moderator_agent_id participant_agent_ids status',
    'war_room_messages': 'id session_id agent_id message_type content',
    'agent_messages': 'id from_agent_id to_agent_id message_type content status',
    'super_agent_configs': 'agent_id project_id',
    'agent_teams': 'id name manager_agent_id', 'team_members': 'team_id agent_id',
}
UNIQUES = {name: (('id',),) for name in REQUIRED
           if name not in {'super_agent_configs', 'team_members', 'task_read_contexts'}}
UNIQUES['task_read_contexts'] = (('task_id',),)
UNIQUES['super_agent_configs'] = (('agent_id',),)
CHECKS = {'project_memories': ('quarantined IN (0,1)', 'revision > 0')}

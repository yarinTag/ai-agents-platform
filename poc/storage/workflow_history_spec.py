"""Version 5 inventory for governed workflow capabilities and retained trace data."""
from . import operational_migration_spec as base
from .migration_queries import ScopedInventory


inventory = ScopedInventory(base.TABLES)
add = inventory.add

WORKFLOW = ('workflow_id', 'workflows', 'id')
EXECUTION = ('execution_id', 'workflow_executions', 'id')
DEPARTMENT = ('department_id', 'departments', 'id')
CONNECTOR = ('connector_id', 'mcp_connectors', 'id')
TASK = ('task_id', 'task_runs', 'run_id')
SESSION = ('session_owner_id', 'workflow_agent_sessions', 'id')
CHECKPOINT = ('owner_id', 'workflow_agent_sessions', 'id')
EVALUATION_RUN = ('execution_id', 'workflow_evaluation_run_revisions', 'execution_id')

add('workflow_schedules', 'workflow_id organization_id department_id principal_id expression next_run_at last_slot last_status',
    integers='workflow_revision', keys=('workflow_id',), own=True,
    anchors=(WORKFLOW, DEPARTMENT, ('principal_id', 'users', 'id')))
add('workflow_schedule_deliveries', 'execution_id workflow_id organization_id department_id principal_id scheduled_at next_publish_at',
    integers='workflow_revision', keys=('execution_id',), own=True,
    anchors=(EXECUTION, WORKFLOW, DEPARTMENT, ('principal_id', 'users', 'id')))
add('workflow_resource_locks', 'organization_id department_id resource_key execution_id',
    integers='paused_clean', reals='pre_dispatch_until', keys=('department_id', 'resource_key'),
    own=True, anchors=(DEPARTMENT, EXECUTION))
add('workflow_webhook_dispatches', 'execution_id workflow_id organization_id department_id resource_key',
    integers='workflow_revision', reals='ready_at next_offer_at', keys=('execution_id',),
    own=True, anchors=(EXECUTION, WORKFLOW, DEPARTMENT))
add('workflow_agent_sessions', 'id execution_id task_id step_key session_id organization_id department_id initiator_id '
    'binding_id connector_id credential_version account channel_id thread_id provider state',
    integers='workflow_revision binding_revision expires_at opened_at max_turns turns', own=True,
    anchors=(EXECUTION, TASK, DEPARTMENT, CONNECTOR, ('binding_id', 'channel_bindings', 'id'),
             ('initiator_id', 'users', 'id')))
add('workflow_agent_session_inputs', 'session_owner_id source_event_id organization_id sender_subject sender_id '
    'kind text state claim_token', integers='sequence received_at', keys=('sequence',), own=True,
    anchors=(SESSION, ('sender_id', 'users', 'id'), ('source_event_id', 'channel_ingress_events', 'id')))
add('workflow_agent_session_checkpoints', 'owner_id checkpoint_json',
    integers='pause_clean resumed input_tokens output_tokens', reals='cost_usd', keys=('owner_id',), anchors=(CHECKPOINT,))
add('workflow_agent_turns', 'task_id organization_id source_json', integers='turn created_at finished_at',
    keys=('task_id', 'turn'), own=True, anchors=(TASK,))
add('workflow_pr_impact_events', 'organization_id connector_id installation_id repository_id repository head_ref '
    'head_sha event_key state merge_sha', integers='pull_number pull_id opened_at occurred_at',
    keys=('connector_id', 'installation_id', 'repository_id', 'pull_id', 'event_key'), own=True, anchors=(CONNECTOR,))
add('workflow_pr_impact_reverts', 'organization_id connector_id installation_id repository_id merge_sha revert_sha '
    'target_ref observed_tip', integers='pull_id observed_at',
    keys=('connector_id', 'installation_id', 'repository_id', 'pull_id', 'merge_sha', 'revert_sha'),
    own=True, anchors=(CONNECTOR,))
add('workflow_pr_impact_scans', 'organization_id execution_id evidence_id lease_token',
    integers='next_scan_at lease_until', keys=('execution_id', 'evidence_id'), own=True, anchors=(EXECUTION,))
add('workflow_evaluation_run_revisions', 'execution_id organization_id department_id workflow_id rubric_sha256',
    integers='workflow_revision', keys=('execution_id',), own=True, anchors=(EXECUTION, DEPARTMENT, WORKFLOW))
add('workflow_online_evaluations', 'id organization_id execution_id workflow_id department_id rubric_sha256 '
    'evidence_sha256 provider model requested_by state scores_json reason',
    integers='workflow_revision created_at finished_at', reals='score', own=True,
    anchors=(EVALUATION_RUN, WORKFLOW, DEPARTMENT, ('requested_by', 'users', 'id')))
add('workflow_evaluation_jobs', 'execution_id organization_id initiator_id state token outcome',
    integers='next_attempt_at lease_until', keys=('execution_id',), own=True,
    anchors=(EVALUATION_RUN, ('initiator_id', 'users', 'id')))
add('task_tool_outputs', 'task_id call_id task_created_at', integers='truncated', blobs='content',
    keys=('task_id', 'call_id'), anchors=(TASK,))

ADDITIONAL_TABLES = tuple(inventory.added)
TABLES = (*base.TABLES, *ADDITIONAL_TABLES)
HELD_TABLES = (*base.HELD_TABLES, *(table.name for table in ADDITIONAL_TABLES))

REFERENCES = {**base.REFERENCES,
    'workflow_schedules': (WORKFLOW, DEPARTMENT),
    'workflow_schedule_deliveries': (EXECUTION, WORKFLOW, DEPARTMENT),
    'workflow_resource_locks': (EXECUTION, DEPARTMENT),
    'workflow_webhook_dispatches': (EXECUTION, WORKFLOW, DEPARTMENT),
    'workflow_agent_sessions': (EXECUTION, TASK, DEPARTMENT),
    'workflow_agent_session_inputs': (SESSION,),
    'workflow_agent_session_checkpoints': (CHECKPOINT,),
    'workflow_agent_turns': (TASK,),
    'workflow_pr_impact_events': (CONNECTOR,),
    'workflow_pr_impact_reverts': (CONNECTOR,),
    'workflow_pr_impact_scans': (EXECUTION,),
    'workflow_evaluation_run_revisions': (EXECUTION, WORKFLOW, DEPARTMENT),
    'workflow_online_evaluations': (EVALUATION_RUN, WORKFLOW, DEPARTMENT),
    'workflow_evaluation_jobs': (EVALUATION_RUN,),
    'task_tool_outputs': (TASK,),
}

# Every field introduced as nullable by the live SQLite schema is retained as
# nullable in the archive. All other fields have the same required boundary.
NULLABLE = {
    'workflow_schedules': {'last_slot', 'last_status'},
    'workflow_schedule_deliveries': {'next_publish_at'},
    'workflow_resource_locks': {'pre_dispatch_until'},
    'workflow_webhook_dispatches': {'next_offer_at'},
    'workflow_agent_session_inputs': {'text', 'claim_token'},
    'workflow_agent_turns': {'finished_at', 'source_json'},
    'workflow_pr_impact_events': {'merge_sha'},
    'workflow_pr_impact_scans': {'lease_token'},
    'workflow_online_evaluations': {'finished_at', 'score', 'scores_json', 'reason'},
    'workflow_evaluation_jobs': {'token', 'outcome'},
}
REQUIRED = {**base.REQUIRED, **{
    table.name: ' '.join(column for column, _ in table.columns if column not in NULLABLE.get(table.name, ()))
    for table in ADDITIONAL_TABLES}}
UNIQUES = {**base.UNIQUES,
    'workflow_schedule_deliveries': (('organization_id', 'workflow_id', 'scheduled_at'),),
    'workflow_resource_locks': (('organization_id', 'execution_id'),),
    'workflow_agent_sessions': (('organization_id', 'task_id'), ('organization_id', 'execution_id', 'step_key'),
                                ('organization_id', 'session_id')),
    'workflow_agent_session_inputs': (('organization_id', 'source_event_id'),),
    'workflow_online_evaluations': (('organization_id', 'execution_id', 'rubric_sha256', 'provider', 'model'),),
}
CHECKS = {**base.CHECKS,
    'workflow_resource_locks': ('paused_clean IN (0,1)', 'pre_dispatch_until IS NULL OR pre_dispatch_until>0'),
    'workflow_agent_sessions': ("state IN ('WAITING','RESUMING','DONE_REQUESTED','CLOSED','REVOKED','EXPIRED')",),
    'workflow_agent_session_inputs': ("kind IN ('MESSAGE','DONE')", "state IN ('QUEUED','CLAIMED','CONSUMED','REJECTED')",
                                      'length(text)<=2048'),
    'workflow_pr_impact_events': ("state IN ('OPEN','CLOSED','MERGED','REVIEW_COMMENT')",),
    'workflow_pr_impact_scans': ('(lease_token IS NULL AND lease_until=0) OR (lease_token IS NOT NULL AND lease_until>0)',),
    'workflow_online_evaluations': ("state IN ('RUNNING','SCORED','FAILED')", 'score BETWEEN 0 AND 100',
                                    "(state='SCORED') = (score IS NOT NULL AND scores_json IS NOT NULL)"),
    'workflow_evaluation_jobs': ("state IN ('QUEUED','LEASED','DONE','SKIPPED')",
                                  "(state='LEASED') = (token IS NOT NULL AND lease_until>0)"),
    'task_tool_outputs': ('truncated IN (0,1)', 'octet_length(content) BETWEEN 1 AND 262144'),
}


def schema_document():
    return {**base.schema_document(), 'format_version': 5,
            'tables': [(table.name, table.columns, table.keys) for table in TABLES],
            'references': REFERENCES, 'required': REQUIRED, 'unique': UNIQUES, 'checks': CHECKS,
            'held_tables': HELD_TABLES, 'recovery_policy': 'archive_only_execution_task_and_workflow_capability_holds_v2',
            'extra_indexes': 'v4_indexes_and_live_interactive_thread_identity_v1'}

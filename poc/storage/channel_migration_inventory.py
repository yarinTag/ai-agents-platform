"""Fixed channel, identity, authoring and hosted-budget inventory for v4."""


def add_tables(inventory):
    add = inventory.add
    add('org_invitations', 'id organization_id department_id email role invite_token '
        'expires_at status created_at', own=True, anchors=(('department_id', 'departments', 'id'),))
    add('identity_challenges', 'id digest organization_id connector_id user_id version subject',
        integers='created_at expires_at consumed', own=True,
        anchors=(('connector_id', 'mcp_connectors', 'id'), ('user_id', 'users', 'id')))
    add('channel_ingress_events', 'id organization_id connector_id provider account event_id '
        'event_type channel_id message_id sender_id', integers='received_at', own=True,
        anchors=(('connector_id', 'mcp_connectors', 'id'),))
    add('channel_ingress_outbox', 'event_id status lease_token',
        integers='attempts available_at lease_until finished_at', keys=('event_id',),
        anchors=(('event_id', 'channel_ingress_events', 'id'),))
    add('channel_ingress_trigger_inputs', 'event_id text', integers='expires_at', keys=('event_id',),
        anchors=(('event_id', 'channel_ingress_events', 'id'),))
    add('channel_trigger_dispatches', 'event_id workflow_id execution_id binding_id principal_id sender_user_id',
        integers='workflow_revision', keys=('event_id', 'workflow_id'),
        anchors=(('event_id', 'channel_ingress_events', 'id'), ('workflow_id', 'workflows', 'id'),
                 ('execution_id', 'workflow_executions', 'id')))
    add('channel_trigger_classifications', 'event_id workflow_id binding_id sender_user_id '
        'principal_id state reason model provider', integers='workflow_revision updated_at',
        reals='confidence', keys=('event_id', 'workflow_id'),
        anchors=(('event_id', 'channel_ingress_events', 'id'), ('workflow_id', 'workflows', 'id')))
    add('channel_ingress_limits', 'connector_id', integers='minute count', keys=('connector_id',),
        anchors=(('connector_id', 'mcp_connectors', 'id'),))
    add('channel_ingress_failures', 'organization_id connector_id code',
        integers='minute occurred_at count', keys=('connector_id', 'minute', 'code'), own=True,
        anchors=(('connector_id', 'mcp_connectors', 'id'),))
    add('hosted_model_requests', 'id organization_id department_id execution_id task_id model '
        'state pricing_json usage_json created_at', integers='reserved_micros charged_micros', own=True,
        anchors=(('department_id', 'departments', 'id'), ('execution_id', 'workflow_executions', 'id'),
                 ('task_id', 'task_runs', 'run_id')))
    add('workflow_builder_jobs', 'id organization_id user_id department_id request_hash request_json '
        'status result_json error provider_id model_id cost_source workflow_id created_at deadline_at',
        integers='input_tokens output_tokens', reals='cost_usd', own=True,
        anchors=(('user_id', 'users', 'id'), ('department_id', 'departments', 'id'),
                 ('workflow_id', 'workflows', 'id')))


REFERENCES = {
    'org_invitations': (('department_id', 'departments', 'id'),),
    'identity_challenges': (('connector_id', 'mcp_connectors', 'id'), ('user_id', 'users', 'id')),
    'channel_ingress_events': (('connector_id', 'mcp_connectors', 'id'),),
    'channel_ingress_outbox': (('event_id', 'channel_ingress_events', 'id'),),
    'channel_ingress_trigger_inputs': (('event_id', 'channel_ingress_events', 'id'),),
    'channel_trigger_dispatches': (('event_id', 'channel_ingress_events', 'id'),
        ('workflow_id', 'workflows', 'id'), ('execution_id', 'workflow_executions', 'id')),
    'channel_trigger_classifications': (('event_id', 'channel_ingress_events', 'id'),
                                       ('workflow_id', 'workflows', 'id')),
    'channel_ingress_limits': (('connector_id', 'mcp_connectors', 'id'),),
    'channel_ingress_failures': (('connector_id', 'mcp_connectors', 'id'),),
    'hosted_model_requests': (('department_id', 'departments', 'id'),),
    'workflow_builder_jobs': (('user_id', 'users', 'id'), ('department_id', 'departments', 'id')),
}
REQUIRED = {
    'org_invitations': 'id organization_id email invite_token expires_at',
    'identity_challenges': 'id digest organization_id connector_id user_id version created_at expires_at consumed',
    'channel_ingress_events': 'id organization_id connector_id provider account event_id event_type '
                              'channel_id message_id received_at',
    'channel_ingress_outbox': 'event_id status attempts available_at',
    'channel_ingress_trigger_inputs': 'event_id text expires_at',
    'channel_trigger_dispatches': 'event_id workflow_id execution_id workflow_revision '
                                  'binding_id principal_id sender_user_id',
    'channel_trigger_classifications': 'event_id workflow_id workflow_revision binding_id '
        'sender_user_id principal_id state reason updated_at',
    'channel_ingress_limits': 'connector_id minute count',
    'channel_ingress_failures': 'organization_id connector_id minute code occurred_at count',
    'hosted_model_requests': 'id organization_id department_id execution_id task_id model '
                             'reserved_micros state pricing_json created_at',
    'workflow_builder_jobs': 'id organization_id user_id department_id request_hash request_json '
        'status provider_id model_id input_tokens output_tokens cost_source created_at deadline_at',
}
UNIQUES = {
    'org_invitations': (('id',), ('invite_token',)),
    'identity_challenges': (('id',), ('digest',)),
    'channel_ingress_events': (('id',),
        ('organization_id', 'connector_id', 'provider', 'account', 'event_id'),
        ('organization_id', 'connector_id', 'provider', 'account', 'channel_id', 'message_id')),
    'channel_ingress_outbox': (('event_id',),),
    'channel_ingress_trigger_inputs': (('event_id',),),
    'channel_trigger_dispatches': (('event_id', 'workflow_id'), ('execution_id',)),
    'channel_trigger_classifications': (('event_id', 'workflow_id'),),
    'channel_ingress_limits': (('connector_id',),),
    'hosted_model_requests': (('id',),), 'workflow_builder_jobs': (('id',),),
}
CHECKS = {
    'identity_challenges': ('consumed IN (0,1)',),
    'channel_ingress_outbox': ("status IN ('QUEUED','PROCESSING','RETRY','COMPLETED','FAILED')",),
    'channel_ingress_trigger_inputs': ('length(text)<=2048',),
    'channel_trigger_classifications': ("state IN ('STARTED','MATCH','NO_MATCH','UNCERTAIN','ERROR')",),
    'hosted_model_requests': ('reserved_micros>=0', "state IN ('RESERVED','SETTLED','UNKNOWN')"),
}

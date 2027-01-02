"""Real SQLite operational fixture; source-only, no workers or external services."""
from contextlib import closing
import sqlite3

import pytest

from storage.collaboration_schema import initialize as collaboration_schema
from tests.test_configuration_migration import source
from tests.test_execution_migration import history_source
from tests.test_agent_migration import agent_source


@pytest.fixture
def operational_source(agent_source):
    with closing(sqlite3.connect(agent_source)) as connection, connection:
        collaboration_schema(connection)
        connection.execute('INSERT INTO org_invitations '
            '(id,organization_id,department_id,email,invite_token,expires_at) '
            "VALUES ('invite-a','org-a','dept-org-a','new@example.invalid','private-invite-token','2026-12-01')")
        connection.execute('INSERT INTO identity_challenges '
            '(id,digest,organization_id,connector_id,user_id,version,created_at,expires_at) '
            "VALUES ('challenge-a','private-challenge-digest','org-a','connector-a','user-org-a','v1',100,400)")
        connection.execute('INSERT INTO channel_ingress_events '
            '(id,organization_id,connector_id,provider,account,event_id,event_type,channel_id,message_id,sender_id,received_at) '
            "VALUES ('event-a','org-a','connector-a','telegram','account-a','provider-event','MESSAGE','channel-a','msg-a','sender-a',100)")
        connection.execute('INSERT INTO channel_ingress_outbox '
            '(event_id,status,attempts,available_at,lease_token,lease_until) '
            "VALUES ('event-a','PROCESSING',1,100,'private-lease-token',160)")
        connection.execute('INSERT INTO channel_ingress_trigger_inputs VALUES (?,?,?)',
                           ('event-a', 'private-channel-text', 400))
        connection.execute('INSERT INTO channel_trigger_dispatches '
            '(event_id,workflow_id,execution_id,workflow_revision,binding_id,principal_id,sender_user_id) '
            "VALUES ('event-a','wf-org-a','exec-a',1,'deleted-binding','user-org-a','user-org-a')")
        connection.execute('INSERT INTO channel_trigger_classifications '
            '(event_id,workflow_id,workflow_revision,binding_id,sender_user_id,principal_id,state,reason,updated_at) '
            "VALUES ('event-a','wf-org-a',1,'deleted-binding','user-org-a','user-org-a','MATCH','MATCH',100)")
        connection.execute("INSERT INTO channel_ingress_limits VALUES ('connector-a',1,1)")
        connection.execute('INSERT INTO channel_ingress_failures VALUES (?,?,?,?,?,?)',
                           ('org-a', 'connector-a', 1, 'INVALID_PROOF', 100, 1))
        connection.execute('INSERT INTO hosted_model_requests '
            '(id,organization_id,department_id,execution_id,task_id,model,reserved_micros,state,pricing_json,created_at) '
            "VALUES ('budget-a','org-a','dept-org-a','exec-a','task-a','internal-model',1250000,'UNKNOWN','{}','2026-11-27')")
        connection.execute('INSERT INTO workflow_builder_jobs '
            '(id,organization_id,user_id,department_id,request_hash,request_json,status,provider_id,model_id,'
            'cost_source,created_at,deadline_at) '
            "VALUES ('builder-a','org-a','user-org-a','dept-org-a','hash-a','{}','GENERATING',"
            "'internal','internal-model','UNKNOWN','2026-11-27','2026-11-28')")
        connection.execute('INSERT INTO cron_jobs '
            '(id,name,cron_expression,agent_id,project_id,prompt,last_run_id,next_run_at) '
            "VALUES ('cron-a','Schedule','0 * * * *','agent-a','project-a','private-scheduled-prompt','task-a','2026-11-28')")
        connection.execute('INSERT INTO agent_interactions '
            '(id,task_id,requester_agent_id,target_approver_id,interaction_type,title,content) '
            "VALUES ('interaction-a','task-a','agent-a','human','APPROVAL','Private title','private-approval-content')")
        connection.execute('INSERT INTO agent_conversations '
            '(id,agent_id,project_id,task_id,runtime_session_id) '
            "VALUES ('conversation-a','agent-a','project-a','task-a','private-runtime-session')")
        connection.execute('INSERT INTO chat_messages '
            '(id,conversation_id,agent_id,task_id,sender_type,message_type,content) '
            "VALUES ('chat-a','conversation-a','agent-a','task-a','user','TEXT','private-chat-content')")
        connection.execute('INSERT INTO project_memories '
            '(id,project_id,title,content,author_agent_id,source_task_id,tags) '
            "VALUES ('memory-a','project-a','Memory','private-memory-content','agent-a','task-a','[]')")
        connection.execute('INSERT INTO war_room_sessions '
            '(id,title,topic,project_id,moderator_agent_id,participant_agent_ids) '
            "VALUES ('war-a','Council','Private topic','project-a','agent-a','[\"agent-a\"]')")
        connection.execute('INSERT INTO war_room_messages (id,session_id,agent_id,content) '
            "VALUES ('war-message-a','war-a','agent-a','private-deliberation')")
        connection.execute('INSERT INTO agent_messages '
            '(id,from_agent_id,to_agent_id,task_id,content) '
            "VALUES ('message-a','agent-a','agent-a','task-a','private-agent-message')")
        connection.execute('INSERT INTO super_agent_configs (agent_id,project_id,require_human_approval_for) '
            "VALUES ('agent-a','project-a','[\"publication\"]')")
        connection.execute('INSERT INTO agent_teams (id,name,manager_agent_id,project_id) '
            "VALUES ('team-a','Squad','agent-a','project-a')")
        connection.execute("INSERT INTO team_members (team_id,agent_id) VALUES ('team-a','agent-a')")
        connection.execute('INSERT INTO event_log '
            '(id,sequence_number,event_type,agent_id,task_id,payload,source,timestamp) '
            "VALUES ('log-a',1,'TASK_STATUS','agent-a','task-a','{}','runtime','2026-11-27')")
        connection.execute('INSERT INTO audit_logs '
            '(id,action,actor,entity_type,entity_id,details,timestamp) '
            "VALUES ('audit-a','TASK_READ','user-org-a','task','task-a',"
            "'{\"organization_id\":\"org-a\",\"private\":\"private-audit-details\"}','2026-11-27')")
    return agent_source

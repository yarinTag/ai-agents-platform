"""Offline native checkpoint wire, encryption, ownership and revocation contracts."""
import base64
import io
import json
from datetime import datetime

import pytest
from poc.tests.test_generic_governance_api import baseline
from runtime.claude_hosted.broker import CredentialBroker
from runtime.claude_hosted.personal_policy import personal_context
from runtime.claude_hosted.session_checkpoint import SessionCheckpoint, checkpoint_root
from runtime.claude_hosted.session_wire import (
    CheckpointReceiver, checkpoint_frames, encode_invocation, read_invocation, validate_transcript,
)
from runtime.claude_hosted.worker import CLI_VERSION, SDK_VERSION
from runtime.file_lock import LeaseBusyError
from runtime.finalization import record_response
from runtime.models import AgentRun, TaskStatus
from runtime.services import RuntimeServices
from runtime_adapter import ClaudeCodeRuntimeAdapter
from storage.hosted_budget import reserve, settle, task_usage
from storage.runtime_settings import OrganizationRuntimeSettings

NATIVE_ID = '54b0d2d8-2cdc-45f6-9888-8951545c93c2'
BODY = 'Private conversation text.'


def transcript(session=NATIVE_ID, text=BODY):
    return b''.join(
        json.dumps({'type': role, 'sessionId': session,
                    'message': {'role': role, 'content': text}}).encode() + b'\n'
        for role in ('user', 'assistant')
    )


def test_checkpoint_round_trip_is_private_and_bounded():
    raw = transcript(text='x' * 40_000)
    invocation = {'checkpoint': True, 'resume_id': NATIVE_ID, 'prompt': 'Continue the conversation.'}
    assert read_invocation(io.BytesIO(encode_invocation(invocation, raw).encode())) == (invocation, raw)
    fresh = {'checkpoint': True, 'resume_id': None, 'prompt': 'Start.'}
    assert read_invocation(io.BytesIO(encode_invocation(fresh).encode())) == (fresh, None)
    with pytest.raises(ValueError):
        read_invocation(io.BytesIO(encode_invocation(fresh).encode() + b'unexpected'))
    with pytest.raises(ValueError):
        encode_invocation(invocation, raw[:-1])
    frames = list(checkpoint_frames(raw, NATIVE_ID))
    receiver = CheckpointReceiver()
    for frame in frames[:-1]:
        receiver.append(frame)
    assert receiver.finish(frames[-1], NATIVE_ID, 'different') == raw
    with pytest.raises(ValueError):
        receiver.append(frames[0])
    receiver = CheckpointReceiver()
    with pytest.raises(ValueError):
        receiver.append(frames[1])
    for frame in frames[:-1]:
        receiver.append(frame)
    with pytest.raises(ValueError, match='seal differs'):
        receiver.finish({**frames[-1], 'sha256': 'invalid'}, NATIVE_ID, '')
    with pytest.raises(ValueError, match='capability'):
        validate_transcript(transcript(), NATIVE_ID, capability=BODY)
    with pytest.raises(ValueError, match='identity'):
        validate_transcript(transcript('54b0d2d8-2cdc-45f6-9888-8951545c93c3'), NATIVE_ID)


@pytest.fixture
def personal(baseline, tmp_path, monkeypatch):
    db, _ = baseline
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(b'x' * 32).decode())
    root = tmp_path / 'hosted-sessions'
    root.mkdir(mode=0o700)
    monkeypatch.setenv('PLATFORM_HOSTED_SESSION_ROOT', str(root))
    credentials = OrganizationRuntimeSettings(db, 'atlas')
    credentials.save({}, {'direct_anthropic': 'private-model-fixture'}, 'atlas_ORG_ADMIN')
    agent = db.get_agent('atlas_engineering')
    agent.runtime_provider = 'claude_code_native'
    agent.model = 'claude-sonnet-4-20250514'
    db.save_agent(agent)
    task = AgentRun('task_native_owned', agent.id, None, 'Start.', TaskStatus.QUEUED,
                    datetime.now(), organization_id='atlas')
    db.save_task_run(task)
    binding = {'version': 1, 'task_id': task.run_id, 'agent_id': agent.id, 'project_id': None,
               'organization_id': 'atlas', 'initiator_id': 'atlas_OPERATOR', 'department_id': 'atlas_engineering'}
    db.bind_task_read_context(binding, authorize=lambda: True)
    task.status = TaskStatus.RUNNING
    db.save_task_run(task)
    return db, task, root, credentials


def test_authorized_native_checkpoint_is_encrypted_and_bound(personal):
    db, task, root, _ = personal
    context, _ = personal_context(db, task)
    assert checkpoint_root() == root
    checkpoint = context.checkpoint('pinned-image', SDK_VERSION, CLI_VERSION)
    with checkpoint.lease():
        with pytest.raises(LeaseBusyError):
            with checkpoint.lease():
                pytest.fail('Concurrent lease acquired')
        checkpoint.commit(NATIVE_ID, transcript())
        assert checkpoint.load(NATIVE_ID) == transcript()
        updated = transcript() + transcript(text='Follow-up.')
        checkpoint.commit(NATIVE_ID, updated)
        assert checkpoint.load(NATIVE_ID) == updated
        moved = context.checkpoint('different-image', SDK_VERSION, CLI_VERSION)
        with pytest.raises(ValueError, match='unavailable'):
            moved.load(NATIVE_ID)
        other = SessionCheckpoint(root, task_id='other-task', binding={})
        with pytest.raises(ValueError, match='unavailable'):
            other.load(NATIVE_ID)
    stored, = root.glob('*.sealed')
    encrypted = stored.read_bytes()
    assert BODY.encode() not in encrypted
    stored.write_bytes(encrypted[:-1] + bytes([encrypted[-1] ^ 1]))
    with pytest.raises(ValueError, match='unavailable'):
        checkpoint.load(NATIVE_ID)


def test_personal_broker_rechecks_actor_and_charges_department(personal, tmp_path):
    db, task, _, credentials = personal
    context, _ = personal_context(db, task)
    broker = CredentialBroker(db, context, tmp_path)
    with pytest.raises(ValueError, match='tool access denied'):
        broker.dispatch('/authorize', broker.token, {'tool': 'Read'})
    identity = reserve(db, context, 0.1, {'rates': [1, 2]})
    settle(db, identity, 0.01, {'input_tokens': 20, 'output_tokens': 5})
    assert task_usage(db, task.run_id)['cost_usd'] == 0.01
    assert db.get_department_monthly_spend('atlas_engineering') == 0.01
    assert db.get_department_monthly_spend('boreal_engineering') == 0
    emitted = []
    broker.on_usage = emitted.append
    identity = reserve(db, context, 0.1, {'rates': [100, 200]})
    broker._record_usage(identity, {'input_tokens': 10, 'output_tokens': 5,
        'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}, 0.1, 100, 200)
    event, = emitted
    assert event['cost_summary']['calls'] == 1
    assert event['session_cost_summary']['calls'] == 2
    assert event['session_cost_summary']['cost_usd'] == 0.012
    db.remove_user_from_department('atlas_engineering', 'atlas_OPERATOR')
    with pytest.raises(ValueError, match='access was revoked'):
        context.authorize(db)
    db.add_user_to_department('atlas_engineering', 'atlas_OPERATOR', role='OPERATOR')
    credentials.save({}, {'direct_anthropic': 'rotated-private-model-fixture'}, 'atlas_ORG_ADMIN')
    with pytest.raises(ValueError, match='credentials changed'):
        context.authorize(db)


def test_personal_hosted_rejects_unbound_and_delegated_history(personal):
    db, task, _, _ = personal
    run = AgentRun('task_native_delegated', task.agent_id, None, 'Delegated.', TaskStatus.RUNNING,
                   datetime.now(), organization_id='atlas', parent_task_id=task.run_id)
    db.save_task_run(run)
    with pytest.raises(ValueError, match='exact personal task'):
        personal_context(db, run)
    task.status = TaskStatus.COMPLETED
    db.save_task_run(task)
    with pytest.raises(ValueError, match='no longer authorized'):
        personal_context(db, task)


def test_native_launch_fails_before_dispatch_when_deployment_is_disabled(personal, monkeypatch):
    db, task, _, _ = personal
    task.status, task.session_id = TaskStatus.COMPLETED, 'sdk_' + NATIVE_ID
    db.save_task_run(task)
    services = RuntimeServices(lambda: db, lambda: db, str, lambda _: '', lambda *_: None)
    adapter = ClaudeCodeRuntimeAdapter(services)
    monkeypatch.delenv('PLATFORM_ENABLE_CLAUDE_SDK', raising=False)
    with pytest.raises(ValueError, match='SDK is disabled'):
        adapter.start_task(task.agent_id, prompt='Continue.', task_id=task.run_id, session_id=task.session_id)
    saved = db.get_task_run(task.run_id)
    assert saved.status == TaskStatus.COMPLETED and saved.prompt == 'Start.'
    assert not adapter._execution_threads


def test_personal_result_only_records_against_the_bound_conversation(personal):
    db, task, _, _ = personal
    own = db.create_agent_session(task.agent_id, close_existing=False)
    other = db.create_agent_session(task.agent_id, close_existing=False)
    db.update_conversation_session(own['id'], claude_session_id='', task_id=task.run_id)
    services = RuntimeServices(lambda: db, lambda: db, str, lambda _: '', lambda *_: None)
    adapter = ClaudeCodeRuntimeAdapter(services)
    task.status, task.result = TaskStatus.COMPLETED, 'Verified answer.'
    record_response(adapter, task, personal_hosted=True)
    messages = db.get_chat_history(task.agent_id, conversation_id=own['id'])
    assert [message['content'] for message in messages] == ['Verified answer.']
    assert db.get_chat_history(task.agent_id, conversation_id=other['id']) == []
    db.update_conversation_session(other['id'], claude_session_id='', task_id=task.run_id)
    task.result = 'Ambiguous response.'
    record_response(adapter, task, personal_hosted=True)
    assert [message['content'] for message in db.get_chat_history(task.agent_id, conversation_id=own['id'])] == ['Verified answer.']
    assert db.get_chat_history(task.agent_id, conversation_id=other['id']) == []

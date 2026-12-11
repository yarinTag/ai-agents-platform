"""Isolated Slack/SQLite native workflow admission, settlement and scope tests."""
import base64

import pytest
from poc.tests.test_generic_governance_api import baseline
from poc.tests.test_hosted_personal_sessions import NATIVE_ID, transcript
from poc.tests.test_workflow_agent_sessions import ACTOR, _open, _reply, slack_headers
from runtime.claude_hosted.workflow_session_policy import workflow_session_context
from runtime.claude_hosted.worker import CLI_VERSION, SDK_VERSION
from runtime.finalization import finalize_run
from runtime.models import TaskStatus
from runtime.services import RuntimeServices
from runtime_adapter import ClaudeCodeRuntimeAdapter
from storage.hosted_budget import reserve, settle
from storage.runtime_settings import OrganizationRuntimeSettings
from storage.workflow_agent_sessions import (SessionConflict, authorize_start, authorize_worker, claim_checkpoint,
    claim_input, mark_pause_clean, open_wait, settle_input, turn_finished)
from workflows.agent_session_config import session_configuration
from workflows.backend_policy import preflight_backends
from workflows.parser import WorkflowParser

EXECUTION = 'interactive-run'


@pytest.fixture
def hosted_workflow(baseline, monkeypatch, tmp_path):
    db, _ = baseline
    root = tmp_path / 'native-checkpoints'
    root.mkdir(mode=0o700)
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(b'z' * 32).decode())
    monkeypatch.setenv('PLATFORM_HOSTED_SESSION_ROOT', str(root))
    monkeypatch.setenv('DIRECT_ANTHROPIC_INPUT_USD_PER_MILLION', '2')
    monkeypatch.setenv('DIRECT_ANTHROPIC_OUTPUT_USD_PER_MILLION', '3')
    cred = OrganizationRuntimeSettings(db, 'atlas')
    cred.save({'runtime_default_model_direct_anthropic': 'claude-sonnet-4-20250514'},
              {'direct_anthropic': 'hosted-fixture-key'}, ACTOR)
    def initial_turn(execution, task):
        monkeypatch.setenv('PLATFORM_WORKFLOW_AGENT_SESSIONS', '1')
        agent = db.get_agent(task.agent_id)
        agent.model = 'claude-sonnet-4-20250514'
        db.save_agent(agent)
        native = task.session_id
        task.status, task.session_id = TaskStatus.RUNNING, None
        db.save_task_run(task)
        context, _ = workflow_session_context(db, task.run_id, execution.id, None)
        assert context.turn == 0 and context.session_id is None
        vault = context.checkpoint('image-fixture', SDK_VERSION, CLI_VERSION)
        with vault.lease():
            vault.commit(NATIVE_ID, transcript())
        task.status, task.session_id = TaskStatus.COMPLETED, native
        db.save_task_run(task)

    db, client, path, identifier, task = _open(baseline, with_checkpoint=True, backend='claude_code',
                                               before_open=initial_turn)
    mark_pause_clean(db, EXECUTION)
    return db, client, path, identifier, task


def _claim_turn(hosted_workflow):
    db, client, path, identifier, task = hosted_workflow
    body = _reply(1, 'Follow up in the same conversation.')
    assert client.post(path, content=body, headers=slack_headers(body)).status_code == 202
    claim = claim_input(db, identifier)
    assert claim['session_id'] == task.session_id
    with pytest.raises(SessionConflict):
        authorize_start(db, task.run_id, 'atlas', EXECUTION, task.session_id, 'unverified')
    authorize_start(db, task.run_id, 'atlas', EXECUTION, task.session_id, claim['claim_token'])
    task.status = TaskStatus.RUNNING
    db.save_task_run(task)
    return claim


def test_saved_workflow_backend_preflights_and_requires_its_session_type(hosted_workflow, monkeypatch):
    db, _, _, _, task = hosted_workflow
    workflow = db.get_workflow('interactive')
    definition = WorkflowParser.from_json(workflow.definition_json)
    monkeypatch.setattr('runtime.claude_hosted.policy.configured_image', lambda: 'verified-image-fixture')
    preflight_backends(definition, db=db, workflow=workflow)
    step = definition.steps[0]
    with pytest.raises(SessionConflict, match='persisted backend'):
        open_wait(db, workflow, EXECUTION, step.key, task.run_id, 'api_' + 'b' * 32, ACTOR,
                  session_configuration(step), checkpoint={})
    with pytest.raises(ValueError, match='independent workflow steps'):
        preflight_backends(definition, playground=True)
    monkeypatch.delenv('PLATFORM_HOSTED_SESSION_ROOT')
    with pytest.raises(ValueError, match='private hosted session storage'):
        preflight_backends(definition, db=db, workflow=workflow)


def test_native_turn_binds_exact_source_and_current_authority(hosted_workflow):
    db, _, _, _, task = hosted_workflow
    _claim_turn(hosted_workflow)
    with pytest.raises(SessionConflict):
        workflow_session_context(db, task.run_id, EXECUTION, 'sdk_00000000-0000-0000-0000-000000000000')
    context, _ = workflow_session_context(db, task.run_id, EXECUTION, task.session_id)
    assert context.turn == 1 and context.execution_id == EXECUTION and context.tools == ()
    assert context.source['initiator_id'] == ACTOR and context.source['initiator_subject'] == 'U12345678'
    vault = context.checkpoint('image-fixture', SDK_VERSION, CLI_VERSION)
    with vault.lease():
        assert vault.load(NATIVE_ID) == transcript()
    with db._get_connection() as conn:
        conn.execute('UPDATE external_identity_links SET subject=? WHERE user_id=?', ('U87654321', ACTOR))
    with pytest.raises(SessionConflict):
        context.authorize(db)


def test_disabled_deployment_finishes_an_undispatched_native_reservation(hosted_workflow, monkeypatch):
    db, _, _, _, task = hosted_workflow
    _claim_turn(hosted_workflow)
    services = RuntimeServices(lambda: db, lambda: db, str, lambda _: '', lambda *_: None)
    adapter = ClaudeCodeRuntimeAdapter(services)
    adapter._runs[task.run_id] = task
    monkeypatch.delenv('PLATFORM_ENABLE_CLAUDE_SDK', raising=False)
    adapter._executor.execute(task.run_id, db.get_agent(task.agent_id), None, 'Continue.', task.session_id, False)
    assert db.get_task_run(task.run_id).status == TaskStatus.FAILED
    assert turn_finished(db, task.run_id, 1)
    assert not adapter._processes


def test_hosted_turn_waits_for_clean_isolation_and_uses_ledger_totals(hosted_workflow):
    db, client, path, identifier, task = hosted_workflow
    claim = _claim_turn(hosted_workflow)
    context, _ = workflow_session_context(db, task.run_id, EXECUTION, task.session_id)
    identity = reserve(db, context, 0.10, {'rates': [1, 2]})
    settle(db, identity, 0.02, {'input_tokens': 20, 'output_tokens': 8})
    with db._get_connection() as conn:
        conn.execute('UPDATE workflow_agent_session_checkpoints SET input_tokens=7, output_tokens=4, cost_usd=0.01 WHERE owner_id=?',
                     (identifier,))
    task.status, task.result = TaskStatus.COMPLETED, 'Verified analysis.'
    task.input_tokens, task.output_tokens, task.cost_usd = 20, 8, 0.02
    services = RuntimeServices(lambda: db, lambda: db, str, lambda _: '', lambda *_: None)
    adapter = ClaudeCodeRuntimeAdapter(services)
    finalize_run(adapter, task, private_session=True, session_turn=context.turn, hosted_session_clean=False)
    assert not turn_finished(db, task.run_id, context.turn)
    assert not settle_input(db, identifier, claim['sequence'], claim['claim_token'])
    finalize_run(adapter, task, private_session=True, session_turn=context.turn, hosted_session_clean=True)
    assert settle_input(db, identifier, claim['sequence'], claim['claim_token'])
    with pytest.raises(SessionConflict):
        authorize_worker(db, task.run_id, EXECUTION, task.session_id, hosted=True)
    done = _reply(2, '/done')
    assert client.post(path, content=done, headers=slack_headers(done)).status_code == 202
    claim = claim_input(db, identifier)
    assert settle_input(db, identifier, claim['sequence'], claim['claim_token'], finished=True)
    restored = claim_checkpoint(db, identifier, db.get_workflow('interactive'))
    assert (restored['input_tokens'], restored['output_tokens'], restored['cost_usd']) == (20, 8, 0.02)
    assert restored['outputs']['follow-up'] == 'Verified analysis.'
    assert claim_checkpoint(db, identifier, db.get_workflow('interactive')) is None

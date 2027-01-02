"""Pilot business settlement requires independent broker and Runner evidence."""
from datetime import datetime, timezone
import hashlib
import json
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field

from governance.sandbox_profile import FrozenContract
from runner.input_payload import canonical
from runner.models import Identifier, OwnedResource
from workflows.runner_admission import resolve_runner_profile
from workflows.runner_pilot import Barrier, current_policy, fingerprint
from .runner_postgres import RunnerConflict
from .runner_queue import _journal
from .runner_submissions import _agent, _enqueue, _require, _workflow, current_input


class BrokerOutcome(FrozenContract):
    organization_id: Identifier
    installation_id: Identifier
    execution_id: Identifier
    attempt_id: Identifier
    task_id: Identifier
    job_uid: Identifier
    recovery_epoch: int = Field(gt=0)
    owner_epoch: int = Field(gt=0)
    plan_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    result_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    model: Identifier
    input_tokens: int = Field(ge=0, lt=2**31)
    output_tokens: int = Field(ge=0, lt=2**31)
    charged_micros: int = Field(ge=0, le=10**10)
    status: Literal['COMPLETED','FAILED']
    finished_at: int = Field(gt=0)

    def message(self):
        return b'runner-inference-outcome/v1\x00' + canonical(self.model_dump())


def record_started(cursor, row):
    org, task, execution = row['organization_id'], row['submission_task_id'], row['execution_id']
    current_input(cursor, row)
    now = datetime.now(timezone.utc).isoformat()
    cursor.execute("""UPDATE task_runs SET status='RUNNING',started_at=%s
                      WHERE organization_id=%s AND run_id=%s AND status='QUEUED'""", (now,org,task))
    _require(cursor.rowcount == 1)
    if task != execution:
        cursor.execute("""UPDATE workflow_step_runs SET status='RUNNING',started_at=%s
            WHERE organization_id=%s AND execution_id=%s AND task_run_id=%s AND status='QUEUED'""",
            (now,org,execution,task))
        _require(cursor.rowcount == 1)
        cursor.execute("""UPDATE workflow_executions SET status='RUNNING',started_at=COALESCE(started_at,%s)
            WHERE organization_id=%s AND id=%s AND status IN ('QUEUED','RUNNING')""", (now,org,execution))
        _require(cursor.rowcount == 1)


def verify_outcome(policy, receipt, signature, output):
    receipt = BrokerOutcome.model_validate(receipt)
    _require(isinstance(output, str) and len(output.encode()) <= 262144
             and receipt.organization_id == policy.organization_id and receipt.installation_id == policy.installation
             and receipt.model == policy.model and receipt.output_tokens <= policy.max_output_tokens
             and receipt.charged_micros <= policy.max_request_micros
             and hashlib.sha256(output.encode()).hexdigest() == receipt.result_sha256
             and type(signature) is bytes and len(signature) == 64)
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(policy.broker_public_key)).verify(signature,receipt.message())
    except InvalidSignature:
        raise RunnerConflict('Invalid inference receipt.') from None
    return receipt


def _advance(cursor, submission, policy, profiles, now):
    org, execution = submission['organization_id'], submission['execution_id']
    wf, definition = _workflow(cursor, org, submission['workflow_id'])
    _, profile = resolve_runner_profile(definition.settings.machine_size, config=profiles)
    cursor.execute("""SELECT q.*,t.prompt,t.status FROM sandbox_runner_queue q JOIN task_runs t
        ON t.run_id=q.task_id AND t.organization_id=q.organization_id
        WHERE q.organization_id=%s AND q.execution_id=%s FOR UPDATE""", (org,execution))
    tasks = {r['step_key']:r for r in cursor.fetchall()}
    barriers = [s for s in definition.steps if isinstance(s,Barrier)]
    _require(set(tasks) == {s.key for s in definition.steps if s not in barriers})
    complete = {k for k,r in tasks.items() if r['status'] == 'COMPLETED'}
    failed = any(r['status'] == 'FAILED' for r in tasks.values())
    if barriers:
        from .runner_reviews import open_review
        cursor.execute("""SELECT step_key,status FROM workflow_step_runs WHERE organization_id=%s
            AND execution_id=%s AND task_run_id IS NULL FOR UPDATE""",(org,execution))
        states = {r['step_key']:r['status'] for r in cursor.fetchall()}
        _require(set(states)=={s.key for s in barriers})
        complete.update(k for k,v in states.items() if v=='COMPLETED')
        if failed:
            cursor.execute("""UPDATE workflow_step_runs SET status='SKIPPED',completed_at=%s
                WHERE organization_id=%s AND execution_id=%s AND task_run_id IS NULL
                AND status='PENDING'""",(now,org,execution))
        else:
            for gate in barriers:
                if states[gate.key]=='PENDING' and set(gate.depends_on)<=complete:
                    open_review(cursor,submission,gate,policy)
                    return
    for step in definition.steps:
        if isinstance(step,Barrier):
            continue
        row = tasks[step.key]
        if row['attempt_id'] or row['status'] == 'CANCELLED':
            continue
        _require(row['agent_id'] == step.agent_id and json.loads(row['depends_json']) == step.depends_on)
        if failed:
            cursor.execute("""UPDATE hosted_model_requests SET state='SETTLED',charged_micros=0
                WHERE organization_id=%s AND id=%s AND task_id=%s AND state='RESERVED'""",
                (org,row['budget_id'],row['task_id']))
            _require(cursor.rowcount == 1)
            cursor.execute("""UPDATE task_runs SET status='CANCELLED',ended_at=%s
                WHERE organization_id=%s AND run_id=%s""", (now,org,row['task_id']))
            status = 'SKIPPED'
        elif set(step.depends_on) <= complete:
            agent = _agent(cursor,org,step.agent_id,policy)
            _require(agent['department_id'] == wf['department_id'] and fingerprint(agent) == row['agent_sha256'])
            from .runner_artifacts import read_sources
            artifacts = read_sources(cursor,submission,definition,step,policy)
            _enqueue(cursor,submission,agent,row['task_id'],row['prompt'],profile,policy,artifacts)
            status = 'QUEUED'
        else:
            continue
        cursor.execute("""UPDATE workflow_step_runs SET status=%s WHERE organization_id=%s AND execution_id=%s
                          AND step_key=%s AND status='PENDING'""", (status,org,execution,step.key))
        _require(cursor.rowcount == 1)
    cursor.execute("""SELECT 1 FROM workflow_step_runs WHERE organization_id=%s AND execution_id=%s
                      AND status NOT IN ('COMPLETED','FAILED','SKIPPED') LIMIT 1""", (org,execution))
    if not cursor.fetchone():
        cursor.execute("""UPDATE workflow_executions SET status=%s,completed_at=%s
            WHERE organization_id=%s AND id=%s""", ('FAILED' if failed else 'COMPLETED',now,org,execution))


def finalize(store, receipt, signature, output):
    """Private broker delivery after verified cleanup. No raw payload in the audit journal."""
    org = store.config.organization_id
    policy, profiles = current_policy(org)
    result = verify_outcome(policy, receipt, signature, output)
    with store.transaction(org) as cursor:
        cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org,org))
        journal = _journal(cursor)
        row, installation = journal.locked_attempt(cursor,org,result.attempt_id)
        cursor.execute("""SELECT o.*,e.receipt_json AS evidence FROM sandbox_runner_outcomes o
            JOIN sandbox_runner_effects e USING (organization_id,attempt_id)
            WHERE o.organization_id=%s AND o.attempt_id=%s AND e.execution_id=%s AND e.effect_id=%s
            AND e.owner_epoch=%s AND e.recovery_epoch=%s AND e.state='SUCCEEDED' FOR UPDATE""",
            (org,result.attempt_id,result.execution_id,'runner-inference:'+result.attempt_id,
             result.owner_epoch,result.recovery_epoch))
        saved = cursor.fetchone()
        _require(saved and saved['receipt_json'] == canonical(result.model_dump()).decode()
                 and saved['output_text'] == output and bytes(saved['signature']) == signature
                 and json.loads(saved['evidence']) == dict(signature=signature.hex()))
        if saved['settled']:
            return
        _require(row['state'] == 'Released' and row['reason'] == 'RELEASE_VERIFIED' and row['revoked']
                 and result.recovery_epoch == store.config.recovery_epoch == installation['recovery_epoch']
                 and row['submission_task_id'] == result.task_id
                 and all(row[k] == getattr(result,k) for k in ('execution_id','installation_id','owner_epoch',
                                                              'recovery_epoch','plan_sha256')))
        jobs = [OwnedResource.model_validate(r) for r in json.loads(row['resources_json']) if r['kind']=='Job']
        _require(len(jobs) == 1 and jobs[0].uid == result.job_uid)
        cursor.execute("""SELECT event,recorded_at FROM sandbox_runner_history WHERE organization_id=%s
            AND attempt_id=%s AND event IN ('ENGINE_START_VERIFIED','RELEASE_VERIFIED') ORDER BY id""",
            (org,result.attempt_id))
        history = cursor.fetchall()
        _require([r['event'] for r in history] == ['ENGINE_START_VERIFIED','RELEASE_VERIFIED']
                 and history[0]['recorded_at'] <= result.finished_at <= min(history[1]['recorded_at'],row['deadline_at']))
        current_input(cursor,row)
        execution, task = result.execution_id, result.task_id
        now = datetime.now(timezone.utc).isoformat()
        cost = result.charged_micros / 1000000
        cursor.execute("""UPDATE hosted_model_requests b SET state='SETTLED',charged_micros=%s,usage_json=%s
            FROM sandbox_runner_queue q WHERE q.organization_id=%s AND q.task_id=%s
            AND b.id=q.budget_id AND b.organization_id=q.organization_id AND b.state='RESERVED'""",
            (result.charged_micros,json.dumps(dict(receipt=result.model_dump(),signature=signature.hex())),org,task))
        _require(cursor.rowcount == 1)
        cursor.execute("""UPDATE task_runs SET status=%s,result=%s,ended_at=%s,input_tokens=%s,output_tokens=%s,
            cost_usd=%s WHERE organization_id=%s AND run_id=%s AND status='RUNNING'""",
            (result.status,output,now,result.input_tokens,result.output_tokens,cost,org,task))
        _require(cursor.rowcount == 1)
        cursor.execute('SELECT * FROM sandbox_runner_submissions WHERE organization_id=%s AND execution_id=%s',
                       (org,execution))
        submission = cursor.fetchone()
        cursor.execute("""UPDATE sandbox_runner_outcomes SET settled=TRUE
            WHERE organization_id=%s AND attempt_id=%s AND NOT settled""",(org,result.attempt_id))
        _require(cursor.rowcount==1)
        if submission['workflow_id']:
            cursor.execute("""UPDATE workflow_step_runs SET status=%s,output_data=%s,completed_at=%s,
                input_tokens=%s,output_tokens=%s,cost_usd=%s WHERE organization_id=%s AND execution_id=%s
                AND task_run_id=%s AND status='RUNNING'""",
                (result.status,output,now,result.input_tokens,result.output_tokens,cost,org,execution,task))
            _require(cursor.rowcount == 1)
            cursor.execute("""UPDATE workflow_executions SET total_cost_usd=COALESCE(total_cost_usd,0)+%s,
                total_input_tokens=COALESCE(total_input_tokens,0)+%s,total_output_tokens=COALESCE(total_output_tokens,0)+%s
                WHERE organization_id=%s AND id=%s AND status='RUNNING'""",
                (cost,result.input_tokens,result.output_tokens,org,execution))
            _require(cursor.rowcount == 1)
            if result.status=='COMPLETED':
                from .runner_artifacts import publish
                publish(cursor,submission,policy,row,result,output)
            _advance(cursor,submission,policy,profiles,now)
        store._insert_audit(cursor,org,'runner.result',submission['initiator_id'],'task',task,
                            dict(status=result.status,attempt=result.attempt_id))

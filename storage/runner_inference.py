"""Trusted controller boundary. Never accept a URL, prompt or price from the Pod."""
import hashlib
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from runner.engine_start_evidence import SignedEngineStart
from runner.internal_inference import Route, client_context, exchange
from runner.input_payload import canonical
from runner.models import OwnedResource
from runner.workload_input_identity import WorkloadInputClaim
from runtime.isolated_inference import request_for
from workflows.runner_pilot import current_policy
from .runner_postgres import RunnerConflict
from .runner_postgres_effects import PostgresRunnerEffects
from .runner_queue import _journal
from .runner_results import BrokerOutcome, finalize, verify_outcome
from .runner_submissions import _require, current_input


def _authorized(cursor, store, policy, claim, token, notice):
    org = store.config.organization_id
    cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE',(org,org))
    journal = _journal(cursor)
    row, installation = journal.locked_attempt(cursor,org,claim.attempt_id)
    journal.check_owner(cursor,row,installation,token,claim.owner_epoch)
    _require(row['submission_task_id'] and row['state'] == 'Running' and row['operation_state']=='IDLE'
             and row['reason']=='ENGINE_START_VERIFIED' and claim.recovery_epoch == store.config.recovery_epoch
             and all(row[k] == getattr(claim,k) for k in ('organization_id','installation_id',
                    'plan_sha256','owner_epoch','recovery_epoch')) and current_policy(org)[0] == policy)
    jobs = [OwnedResource.model_validate(r) for r in json.loads(row['resources_json']) if r['kind']=='Job']
    _require(len(jobs)==1 and jobs[0].uid == claim.job_uid)
    evidence = PostgresRunnerEffects.effect(cursor,org,row['execution_id'],'runner-engine-start:'+claim.attempt_id)
    _require(evidence['state']=='SUCCEEDED' and evidence['attempt_id']==claim.attempt_id
             and evidence['owner_epoch']==claim.owner_epoch and evidence['recovery_epoch']==claim.recovery_epoch
             and hashlib.sha256(evidence['receipt_json'].encode()).hexdigest()==evidence['request_sha256'])
    observed = SignedEngineStart.model_validate_json(evidence['receipt_json']).observation
    data = current_input(cursor,row)
    expected, body = request_for(data)
    _require(observed.workload == claim and observed.consumed_input_sha256 == hashlib.sha256(data).hexdigest()
             and type(notice) is bytes and expected == notice)
    return journal, row, body


def infer(store, *, claim, token, notice, route, signer, ca, certificate, key):
    """One call from the attested exec relay after independently verified engine start."""
    claim = WorkloadInputClaim.model_validate(claim)
    org = store.config.organization_id
    policy, _ = current_policy(org)
    route = Route.model_validate(route)
    route.check(policy)
    _require(isinstance(signer,Ed25519PrivateKey)
             and signer.public_key().public_bytes_raw().hex()==policy.broker_public_key)
    identifier = 'runner-inference:'+claim.attempt_id
    args = org, claim.attempt_id, token, claim.owner_epoch, identifier
    auth = store, policy, claim, token, notice
    with store.transaction(org) as cursor:
        _, _, body = _authorized(cursor,*auth)
    context = client_context(route,ca,certificate,key)
    started = False

    def authorize():
        nonlocal started
        with store.transaction(org) as cursor:
            journal, _, verified = _authorized(cursor,*auth)
            _require(body == verified)
            effects = PostgresRunnerEffects(journal)
            effects.reserve(*args,hashlib.sha256(body).hexdigest())
            effects.begin(*args)
        started = True

    try:
        output, usage = exchange(route,context,body,policy,authorize)
        with store.transaction(org) as cursor:
            journal, row, verified = _authorized(cursor,*auth)
            _require(started and verified == body)
            receipt = BrokerOutcome(organization_id=org, installation_id=claim.installation_id,
                execution_id=row['execution_id'], attempt_id=claim.attempt_id, task_id=row['submission_task_id'],
                job_uid=claim.job_uid, recovery_epoch=claim.recovery_epoch, owner_epoch=claim.owner_epoch,
                plan_sha256=claim.plan_sha256, result_sha256=hashlib.sha256(output.encode()).hexdigest(),
                model=policy.model, finished_at=journal.now(cursor), **usage)
            signature = signer.sign(receipt.message())
            verify_outcome(policy,receipt,signature,output)
            cursor.execute("""INSERT INTO sandbox_runner_outcomes
                (organization_id,attempt_id,receipt_json,signature,output_text) VALUES (%s,%s,%s,%s,%s)""",
                (org,claim.attempt_id,canonical(receipt.model_dump()).decode(),signature,output))
            PostgresRunnerEffects(journal).settle(*args,'SUCCEEDED',dict(signature=signature.hex()))
            journal.revoke(org,claim.attempt_id)
        return receipt
    except Exception:
        if started:
            with store.transaction(org) as cursor:
                PostgresRunnerEffects(_journal(cursor)).settle(*args,'UNKNOWN')
        raise RunnerConflict('Private inference did not return a confirmed outcome.') from None


def finalize_pending(store, attempt_id):
    org = store.config.organization_id
    with store.transaction(org) as cursor:
        cursor.execute("""SELECT * FROM sandbox_runner_outcomes
            WHERE organization_id=%s AND attempt_id=%s""",(org,attempt_id))
        row = cursor.fetchone()
        _require(row)
        receipt = BrokerOutcome.model_validate_json(row['receipt_json'])
        _require(receipt.attempt_id == attempt_id)
    return finalize(store,receipt,bytes(row['signature']),row['output_text'])

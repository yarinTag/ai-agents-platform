"""One trusted controller invocation per attested guest. No Pod network or provider keys."""
import secrets
import time

from runtime.isolated_inference import request_for
from storage.runner_inference import infer, finalize_pending
from storage.runner_postgres import RunnerConflict
from storage.runner_submissions import current_input
from .monitor_lifecycle import RunnerLifecycleMonitor
from .starting import PostgresClusterStarter
from .workload_input_broker import RunnerWorkloadInputBroker
from .workload_input_identity import WorkloadInputProof
from .pilot_relay import confirm_stream, peer as _peer


def _notice(channel,expected,deadline):
    # Never treat model stdout, Pod names, or a partial frame as consumption evidence.
    frame = bytearray()
    while len(frame)<=1024:
        remaining = deadline-time.time()
        if remaining<=0:
            break
        channel.settimeout(min(remaining,10))
        chunk = channel.recv(1025-len(frame))
        if not chunk:
            break
        frame.extend(chunk)
        if b'\n' in frame:
            if time.time()<deadline and bytes(frame)==expected+b'\n':
                return expected
            break
    raise RunnerConflict('Invalid guest consumption confirmation.')


def _stop_owned(journal,org,attempt,token,epoch):
    """Failure cannot revoke a newer owner or another recovery epoch."""
    with journal.transaction(org) as cursor:
        row,installation = journal.locked_attempt(cursor,org,attempt)
        if (not row['revoked'] and row['owner_epoch']==epoch and row['submission_task_id']
                and row['recovery_epoch']==installation['recovery_epoch']
                and secrets.compare_digest(row['claim_token'] or '',token)):
            cursor.execute("""UPDATE sandbox_runner_attempts SET revoked=TRUE,state='Stopping',
                reason='PILOT_RELAY_FAILED',revision=revision+1,updated_at=%s
                WHERE organization_id=%s AND attempt_id=%s""",(journal.now(cursor),org,attempt))
            journal.history(cursor,row,'PILOT_RELAY_FAILED')


def run_guest(store,starter,monitor,broker,channel,*,proof,token,workload_policy,inference):
    """A deployment-owned private relay forwards bytes to one attested guest exec stream."""
    if (not isinstance(starter,PostgresClusterStarter) or not isinstance(monitor,RunnerLifecycleMonitor)
            or not isinstance(broker,RunnerWorkloadInputBroker) or not callable(workload_policy)):
        raise TypeError('Pinned Start, input and monitor services required.')
    proof = WorkloadInputProof.model_validate(proof)
    claim = proof.claim
    org,attempt,epoch = claim.organization_id,claim.attempt_id,claim.owner_epoch
    if org!=store.config.organization_id or claim.recovery_epoch!=store.config.recovery_epoch:
        raise RunnerConflict('Workload outside the installed scope.')
    journal = starter.journal
    peer = _peer(channel)
    payload = broker.read(peer,proof)
    expected,_ = request_for(payload)
    confirm_stream(channel,proof,min(claim.expires_at,time.time()+10))
    with journal.transaction(org) as cursor:
        row,installation = journal.locked_attempt(cursor,org,attempt)
        journal.check_owner(cursor,row,installation,token,epoch)
        if (row['state']!='Ready' or row['operation']!='Start' or row['operation_state']!='STARTED'
                or row['installation_id']!=claim.installation_id or row['plan_sha256']!=claim.plan_sha256
                or not row['submission_task_id'] or current_input(cursor,row)!=payload):
            raise RunnerConflict('Workload changed after attestation.')

        deadline = min(claim.expires_at,row['deadline_at'],row['lease_until'])
        revision = journal.reserve_stream(cursor,row)
    try:
        remaining = deadline-time.time()
        if remaining<=0 or _peer(channel)!=peer:
            raise RunnerConflict('Guest handoff expired.')
        channel.settimeout(min(remaining,10))
        channel.sendall(len(payload).to_bytes(4,'big')+payload)
        notice = _notice(channel,expected,deadline)
        monitor.observe_running(starter,org,attempt,token,epoch,revision,workload_policy)
        receipt = infer(store,claim=claim,token=token,notice=notice,**inference)
    except BaseException:
        _stop_owned(journal,org,attempt,token,epoch)
        raise
    try:
        channel.settimeout(2)
        channel.sendall(b'1')
    except OSError:
        # A lost ACK cannot change a committed receipt or grant replay.
        pass
    return receipt


def release_and_settle(store,monitor,releaser,attempt,revision):
    """Release and business settlement are independent commits. Recover via settle_released."""
    if not isinstance(monitor,RunnerLifecycleMonitor):
        raise TypeError('Pinned monitor required.')
    monitor.observe_release(releaser,store.config.organization_id,attempt,revision)
    return finalize_pending(store,attempt)


def settle_released(store,*,limit=16,after=''):
    """Restart path. No inference, submission or cluster mutation is permitted here."""
    if type(limit) is not int or not 1<=limit<=64 or not isinstance(after,str) or len(after)>32:
        raise ValueError('Expected a bounded batch.')
    org = store.config.organization_id
    with store.transaction(org) as cursor:
        cursor.execute("""SELECT o.attempt_id FROM sandbox_runner_outcomes o
            JOIN sandbox_runner_attempts a USING (organization_id,attempt_id)
            WHERE o.organization_id=%s AND a.recovery_epoch=%s AND a.submission_task_id IS NOT NULL
            AND NOT o.settled AND a.state='Released' AND a.reason='RELEASE_VERIFIED' AND a.revoked
            AND o.attempt_id>%s ORDER BY o.attempt_id LIMIT %s""",(org,store.config.recovery_epoch,after,limit))
        attempts = [r['attempt_id'] for r in cursor.fetchall()]
    statuses = {}
    for attempt in attempts:
        try:
            finalize_pending(store,attempt)
            statuses[attempt]='SETTLED'
        except (ValueError,PermissionError):
            statuses[attempt]='HELD'
    return statuses

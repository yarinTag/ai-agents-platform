"""Supervise a separately enrolled no-input Job with PostgreSQL and independent termination."""
import asyncio
import hashlib
import json
import secrets
import ssl

from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_effects import PostgresRunnerEffects
from storage.runner_postgres_cleanup import PostgresRunnerCleanup
from .custom_engine import custom_policy, enroll
from .custom_events import supervise
from .engine_start_evidence import SignedEngineStart, verify_engine_start
from .input_payload import encode_input_payload
from .kubernetes_transport import KubernetesTransport
from .models import RunnerPlan, OwnedResource
from .monitor_lifecycle import RunnerLifecycleMonitor
from .readiness import connection_sha256
from .starting import PostgresClusterStarter


def exit_code(pod,claim,container_id):
    """Accept exactly the original agent container. A Job condition alone proves no exit."""
    try:
        meta = pod['metadata']
        owner, = meta['ownerReferences']
        status, = pod['status']['containerStatuses']
        term = status['state']['terminated']
        if (pod['kind']=='Pod' and pod['apiVersion']=='v1' and meta['uid']==claim.pod_uid
                and meta['name']==claim.pod_name and pod['spec']['nodeName']==claim.node_name
                and owner['kind']=='Job' and owner['apiVersion']=='batch/v1' and owner['controller'] is True
                and owner['uid']==claim.job_uid and status['name']=='agent'
                and status['containerID']==container_id and term['containerID']==container_id
                and type(status['restartCount']) is int and status['restartCount']==0
                and pod['status']['phase'] in ('Succeeded','Failed') and term['finishedAt']
                and set(status['state'])=={'terminated'} and type(term['exitCode']) is int
                and (term['exitCode']!=0 or (pod['status']['phase']=='Succeeded'
                     and term.get('signal',0)==0 and term['reason']=='Completed'))):
            return term['exitCode']
    except (KeyError,TypeError,ValueError):
        pass
    raise RunnerConflict('Custom engine exit evidence unavailable.')


def _channel_identity(writer):
    channel = writer.get_extra_info('ssl_object')
    if (not isinstance(channel,(ssl.SSLObject,ssl.SSLSocket))
            or channel.context.verify_mode!=ssl.CERT_REQUIRED or channel.version() not in ('TLSv1.2','TLSv1.3')
            or not channel.getpeercert(binary_form=True)):
        raise RunnerConflict('Private engine relay required.')
    peer = 'sha256:'+hashlib.sha256(channel.getpeercert(binary_form=True)).hexdigest()
    return hashlib.sha256(peer.encode()).hexdigest()


class CustomController:
    """One installation. The relay and Pod observer operate outside the workload."""
    def __init__(self,starter,monitor,cleanup,*,bundle,public_key,trust,load_trust,cleanup_policy):
        if (not isinstance(starter,PostgresClusterStarter) or not isinstance(monitor,RunnerLifecycleMonitor)
                or not isinstance(cleanup,PostgresRunnerCleanup) or cleanup.journal is not starter.journal
                or not cleanup.trust or cleanup.trust.cluster_connection_sha256!=connection_sha256(starter.connection)
                or not callable(load_trust) or not callable(cleanup_policy) or not starter.monitor_key):
            raise RunnerConflict('Current installation, monitor, and cleanup authority required.')
        self.entry = enroll(bundle,public_key,trust)
        self.policy = custom_policy(self.entry,starter.current_policy,load_trust)
        self.starter = PostgresClusterStarter(starter.journal,starter.connection,starter.token_provider,
            self.policy,starter.ready_trust,monitor_key=starter.monitor_key)
        self.monitor,self.cleanup,self.cleanup_policy = monitor,cleanup,cleanup_policy

    async def consume(self,attempt,token,epoch,reader,writer):
        """Consume a trusted deployment's one-shot, mTLS-bound stdout stream."""
        org = self.entry.manifest.organization_id
        journal = self.starter.journal
        stopping = False

        def stop():
            nonlocal stopping
            with journal.transaction(org) as cursor:
                row,installation = journal.locked_attempt(cursor,org,attempt)
                if (row['owner_epoch']!=epoch or not secrets.compare_digest(row['claim_token'] or '',token)
                        or row['recovery_epoch']!=installation['recovery_epoch'] or row.get('submission_task_id')
                        or row['state']!='Running' or row['revoked']):
                    raise RunnerConflict('Stale custom engine owner.')
                cursor.execute("""UPDATE sandbox_runner_attempts SET state='Stopping',revoked=TRUE,
                    revision=revision+1,reason='CUSTOM_ENGINE_STOP',updated_at=%s
                    WHERE organization_id=%s AND attempt_id=%s RETURNING revision""",
                    (journal.now(cursor),org,attempt))
                revision = cursor.fetchone()['revision']
                journal.history(cursor,row,'CUSTOM_ENGINE_STOP')
            stopping = True
            return revision

        def current(plan):
            with journal.transaction(org) as cursor:
                row,installation = journal.locked_attempt(cursor,org,attempt)
                if not stopping:
                    journal.check_owner(cursor,row,installation,token,epoch)
                return (row['state']==('Stopping' if stopping else 'Running')
                        and row['revoked']==stopping and not row.get('submission_task_id')
                        and row['owner_epoch']==epoch and row['plan_sha256']==plan.fingerprint()
                        and row['recovery_epoch']==installation['recovery_epoch']==claim.recovery_epoch
                        and row['installation_id']==claim.installation_id
                        and self.policy(cursor,plan) is True)

        async def request_stop(_):
            if not stopping:
                stop()

        async def terminated(_):
            revision = stop()
            result = await asyncio.to_thread(self.monitor.observe_termination,self.cleanup,org,attempt,
                                              revision,authorize=self.cleanup_policy)
            return result['reason']=='TERMINATION_VERIFIED'

        def observe_exit(plan):
            with KubernetesTransport(plan,self.starter.connection,self.starter.token_provider,
                                     lambda *_: False) as transport:
                pod = transport.workload_pod(claim.pod_name)
                return exit_code(pod,claim,observation.container_id)

        reserved = False
        try:
            with journal.transaction(org) as cursor:
                row,installation = journal.locked_attempt(cursor,org,attempt)
                journal.check_owner(cursor,row,installation,token,epoch)
                plan = RunnerPlan.model_validate_json(row['plan_json'])
                if (row['state']!='Running' or row.get('submission_task_id') or plan.fingerprint()!=row['plan_sha256']
                        or plan.attempt.organization_id!=org or plan.attempt.attempt_id!=attempt
                        or row['reason']!='ENGINE_START_VERIFIED' or row['operation_state']!='IDLE'
                        or plan.profile.image!=self.entry.manifest.image or self.policy(cursor,plan) is not True):
                    raise RunnerConflict('No eligible custom Job.')
                proof = PostgresRunnerEffects.effect(cursor,org,row['execution_id'],'runner-engine-start:'+attempt)
                signed = SignedEngineStart.model_validate_json(proof['receipt_json'])
                observation = verify_engine_start(signed,self.starter.monitor_key,now=journal.now(cursor))
                claim = observation.workload
                jobs = [OwnedResource.model_validate(x) for x in json.loads(row['resources_json']) if x['kind']=='Job']
                empty = encode_input_payload(plan,row['installation_id'],[],None)
                if (proof['state']!='SUCCEEDED' or proof['attempt_id']!=attempt or proof['owner_epoch']!=epoch
                        or proof['recovery_epoch']!=row['recovery_epoch'] or claim.recovery_epoch!=row['recovery_epoch']
                        or claim.installation_id!=row['installation_id']
                        or hashlib.sha256(proof['receipt_json'].encode()).hexdigest()!=proof['request_sha256']
                        or claim.owner_epoch!=epoch or claim.attempt_id!=attempt or claim.organization_id!=org
                        or claim.plan_sha256!=plan.fingerprint() or len(jobs)!=1 or jobs[0].uid!=claim.job_uid
                        or _channel_identity(writer)!=claim.peer_sha256 or plan.base_version!=0
                        or hashlib.sha256(empty).hexdigest()!=plan.input_sha256
                        or observation.consumed_input_sha256!=plan.input_sha256):
                    raise RunnerConflict('Custom workload binding mismatch.')
                journal.reserve_stream(cursor,row)
            reserved = True
            return await supervise(plan,reader,current=current,wait_exit=lambda p: asyncio.to_thread(observe_exit,p),
                                   verify_termination=terminated,request_stop=request_stop)
        except BaseException:
            if reserved and not stopping:
                stop()
            raise
        finally:
            writer.close()

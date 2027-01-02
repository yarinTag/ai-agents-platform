"""Private output transfer within one pinned workflow. Never promotes an environment."""
import hashlib
import json

from runner.models import RunnerPlan
from workflows.runner_pilot import Step, fingerprint
from .artifact_access import PostgresArtifactAccess, canonical, check_quarantine, load_manifest
from .runner_postgres import PostgresRunnerJournal
from .runner_submissions import _agent, _input, _require, _workflow


def _manifest(cursor,item,policy,row,plan,step,result,output,parents):
    org = item['organization_id']
    cursor.execute("""SELECT inputs_json FROM agent_artifact_inputs
        WHERE organization_id=%s AND attempt_id=%s FOR SHARE""",(org,row['attempt_id']))
    binding = cursor.fetchone()
    _require(binding)
    inputs = json.loads(binding['inputs_json'])
    access = inputs['access']
    _require(inputs['input_sha256']==plan.input_sha256 and inputs['parents']==[]
             and access['audience']==[item['initiator_id']] and access['ancestors']==[]
             and access['schema_version']==1)
    ancestors = {snapshot for part in parents for snapshot in [part['snapshot'],*part['ancestors']]}
    inherited = [source for part in parents for source in part['sources']]
    sources = PostgresArtifactAccess._sources(access['sources']+inherited)
    return dict(schema_version=1,organization_id=org,installation_id=policy.installation,
        execution_id=item['execution_id'],attempt_id=row['attempt_id'],environment_id=plan.environment_id,
        domain_id=plan.domain_id,agent_id=plan.agent_id,initiator_id=plan.initiator_id,
        base_version=0,owner_epoch=result.owner_epoch,recovery_epoch=result.recovery_epoch,
        sha256=result.result_sha256,size=len(output.encode()),state_type='opaque-data',trust_level='untrusted',
        retention_until=result.finished_at+policy.artifact_retention_seconds,
        access={**access,'ancestors':sorted(ancestors),'sources':sources},
        provenance=dict(kind='runner-outcome.v1',step_key=step.key,task_id=result.task_id,
            plan_sha256=result.plan_sha256,definition_sha256=item['definition_sha256'],
            parents={p['source']['resource_id']:p['snapshot'] for p in parents}))


def publish(cursor,item,policy,row,result,output):
    """Called only from verified finalization, before DAG advancement in the same transaction."""
    org = item['organization_id']
    _,definition = _workflow(cursor,org,item['workflow_id'])
    cursor.execute("""SELECT step_key FROM sandbox_runner_queue
        WHERE organization_id=%s AND execution_id=%s AND attempt_id=%s AND task_id=%s""",
        (org,item['execution_id'],row['attempt_id'],result.task_id))
    key = cursor.fetchone()['step_key']
    step = next(s for s in definition.steps if s.key==key)
    if not isinstance(step,Step) or not step.publish_artifact:
        return
    _require(item['kind']=='workflow' and policy.artifact_retention_seconds)
    plan = RunnerPlan.model_validate_json(row['plan_json'])
    parents = read_sources(cursor,item,definition,step,policy)
    manifest = _manifest(cursor,item,policy,row,plan,step,result,output,parents)
    snapshot = fingerprint(manifest)
    cursor.execute("""INSERT INTO agent_artifact_manifests
        (organization_id,snapshot_id,attempt_id,environment_id,domain_id,manifest_json,manifest_sha256,created_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",(org,snapshot,row['attempt_id'],plan.environment_id,
        plan.domain_id,canonical(manifest),snapshot,PostgresRunnerJournal.now(cursor)))


def read_sources(cursor,item,definition,step,policy):
    """Rebuild the signed chain once per producer. Only direct selections enter the new input."""
    if not step.artifact_inputs:
        return []
    return _resolve(cursor,item,definition,step.artifact_inputs,policy)


def reviewed_snapshots(cursor,item,definition,previous,policy):
    keys = [s.key for s in definition.steps if isinstance(s,Step) and s.publish_artifact and s.key in previous]
    if not keys:
        return {}
    return {part['source']['resource_id']:part['snapshot'] for part in _resolve(cursor,item,definition,keys,policy)}


def _resolve(cursor,item,definition,keys,policy):
    from .runner_results import BrokerOutcome, verify_outcome
    org,execution = item['organization_id'],item['execution_id']
    _require(item['kind']=='workflow' and org==policy.organization_id and policy.artifact_retention_seconds
             and item['policy_sha256']==fingerprint(policy.model_dump()))
    installation = PostgresRunnerJournal.installation(cursor,org,policy.installation)
    _require(installation['recovery_epoch']==item['recovery_epoch'])
    by_key = {s.key:s for s in definition.steps if isinstance(s,Step)}
    seen = {}

    def resolve(key):
        if key in seen:
            return seen[key]
        producer = by_key[key]
        _require(producer.publish_artifact)
        parents = [resolve(k) for k in producer.artifact_inputs]
        cursor.execute("""SELECT a.*,q.task_id,q.agent_sha256,t.prompt,t.result,o.receipt_json,
            o.signature,o.output_text,w.output_data FROM sandbox_runner_queue q
            JOIN sandbox_runner_attempts a USING (organization_id,execution_id,attempt_id)
            JOIN sandbox_runner_outcomes o USING (organization_id,attempt_id)
            JOIN task_runs t ON t.organization_id=q.organization_id AND t.run_id=q.task_id
                AND t.agent_id=q.agent_id
            JOIN workflow_step_runs w ON w.organization_id=q.organization_id AND w.execution_id=q.execution_id
                AND w.step_key=q.step_key AND w.task_run_id=q.task_id AND w.agent_id=q.agent_id
            WHERE q.organization_id=%s AND q.execution_id=%s AND q.step_key=%s AND q.agent_id=%s
                AND a.submission_task_id=q.task_id AND a.revoked AND a.state='Released'
                AND a.reason='RELEASE_VERIFIED' AND o.settled AND t.status='COMPLETED'
                AND w.status='COMPLETED' FOR SHARE""",(org,execution,key,producer.agent_id))
        row = cursor.fetchone()
        _require(row and row['result']==row['output_data']==row['output_text'])
        output = row['output_text']
        result = verify_outcome(policy,BrokerOutcome.model_validate_json(row['receipt_json']),
                                bytes(row['signature']),output)
        plan = RunnerPlan.model_validate_json(row['plan_json'])
        agent = _agent(cursor,org,producer.agent_id,policy)
        _require(result.status=='COMPLETED' and result.recovery_epoch==item['recovery_epoch']
                 and all(getattr(result,k)==row[k] for k in ('execution_id','attempt_id','owner_epoch',
                       'recovery_epoch','plan_sha256','task_id','installation_id'))
                 and plan.fingerprint()==result.plan_sha256 and plan.initiator_id==item['initiator_id']
                 and plan.attempt.organization_id==org and plan.attempt.attempt_id==result.attempt_id
                 and plan.agent_id==producer.agent_id and agent['department_id']==item['department_id']
                 and fingerprint(agent)==row['agent_sha256'])
        data = _input(plan,policy,agent,row['task_id'],row['prompt'],'workflow',parents)
        _require(hashlib.sha256(data).hexdigest()==plan.input_sha256)
        cursor.execute("""SELECT inputs_json FROM agent_artifact_inputs
            WHERE organization_id=%s AND attempt_id=%s FOR SHARE""",(org,row['attempt_id']))
        inputs = cursor.fetchone()
        _require(inputs and json.loads(inputs['inputs_json'])['access']['sources']==
                 PostgresArtifactAccess._sources([part['source'] for part in json.loads(data)['sources']]))
        manifest = _manifest(cursor,item,policy,row,plan,producer,result,output,parents)
        snapshot = fingerprint(manifest)
        _require(load_manifest(cursor,org,snapshot)==manifest
                 and manifest['retention_until']>PostgresRunnerJournal.now(cursor))
        check_quarantine(cursor,org,policy.installation,snapshot,manifest['access'])
        part = dict(source=dict(resource_id=key,classification='workflow-output',
                    intended_use='isolated-inference',version=result.result_sha256),
                    content=output.encode(),snapshot=snapshot,ancestors=manifest['access']['ancestors'],
                    sources=manifest['access']['sources'])
        seen[key] = part
        return part

    return [resolve(k) for k in keys]

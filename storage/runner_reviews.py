"""Transactional barriers for tool-free PostgreSQL workflows."""
from datetime import datetime, timezone
import hashlib
import json

from governance.policy import RANK
from workflows.runner_pilot import Barrier, Step, current_policy, fingerprint
from .postgres_identity import load_actor
from .runner_postgres import PostgresRunnerJournal
from .runner_submissions import _agent, _identity, _require, _workflow


def revision_author(cursor, org, wf):
    cursor.execute("""SELECT actor_id,snapshot_json FROM workflow_revisions
        WHERE organization_id=%s AND workflow_id=%s AND revision=%s FOR SHARE""",
        (org,wf['id'],wf['revision']))
    row = cursor.fetchone()
    _require(row and row['actor_id'])
    snapshot = json.loads(row['snapshot_json'])
    _require(all(snapshot[k] == wf[k] for k in ('definition_json','department_id')))
    return row['actor_id']


def evidence(cursor, item, key, policy, *, claimed=False):
    org, execution, dept = item['organization_id'],item['execution_id'],item['department_id']
    _identity(cursor,org,policy,item['recovery_epoch'],item['identity_sha256'])
    load_actor(cursor,org,item['initiator_id']).require(dept,2)
    wf, definition = _workflow(cursor,org,item['workflow_id'])
    _require(item['kind']=='workflow' and item['policy_sha256']==fingerprint(policy.model_dump())
             and wf['department_id']==dept and wf['revision']==item['workflow_revision']
             and fingerprint(wf['definition_json'])==item['definition_sha256'])
    author = revision_author(cursor,org,wf)
    gate = next((s for s in definition.steps if s.key==key and isinstance(s,Barrier)),None)
    _require(gate)
    cursor.execute("""SELECT trigger_payload FROM workflow_executions WHERE organization_id=%s AND id=%s
        AND department_id=%s AND workflow_id=%s AND status=%s FOR SHARE""",
        (org,execution,dept,wf['id'],'RUNNING' if claimed else 'WAITING_APPROVAL'))
    run = cursor.fetchone()
    _require(run)
    original = json.loads(run['trigger_payload'])['input']
    _require(fingerprint(['workflow',wf['id'],original])==item['request_sha256'])
    cursor.execute("""SELECT q.*,t.prompt,t.result,t.status,b.state,b.reserved_micros,b.charged_micros
        FROM sandbox_runner_queue q JOIN task_runs t ON t.organization_id=q.organization_id
        AND t.run_id=q.task_id AND t.agent_id=q.agent_id JOIN hosted_model_requests b
        ON b.organization_id=q.organization_id AND b.task_id=q.task_id AND b.id=q.budget_id
        AND b.execution_id=q.execution_id AND b.model=t.model
        WHERE q.organization_id=%s AND q.execution_id=%s AND b.department_id=%s AND b.model=%s FOR SHARE""",
        (org,execution,dept,policy.model))
    tasks = {r['step_key']:r for r in cursor.fetchall()}
    _require(set(tasks)=={s.key for s in definition.steps if isinstance(s,Step)})
    previous = ancestors(definition,gate)
    from .runner_artifacts import reviewed_snapshots
    snapshots = reviewed_snapshots(cursor,item,definition,previous,policy)
    actions, outputs = [], []
    for step in definition.steps:
        if isinstance(step,Barrier):
            continue
        task = tasks[step.key]
        agent = _agent(cursor,org,step.agent_id,policy)
        _require(task['agent_id']==step.agent_id and agent['department_id']==dept
                 and task['agent_sha256']==fingerprint(agent)
                 and task['prompt']==step.prompt_template.replace('{{input}}',original)
                 and json.loads(task['depends_json'])==step.depends_on)
        if step.key in previous:
            _require(task['status']=='COMPLETED' and task['state']=='SETTLED' and task['attempt_id'])
            # Reviewing a workflow must not widen a private artifact audience.
            value = (dict(snapshot_id=snapshots.get(step.key),result_sha256=hashlib.sha256(task['result'].encode()).hexdigest())
                     if step.publish_artifact or step.artifact_inputs else dict(output=task['result']))
            outputs.append(dict(step=step.key,charged_micros=task['charged_micros'],**value))
        else:
            _require(task['reserved_micros']==policy.max_request_micros and (claimed or
                     (task['status']=='QUEUED' and not task['attempt_id'] and task['state']=='RESERVED')))
            actions.append(dict(step=step.key,agent_id=step.agent_id,config_sha256=task['agent_sha256'],
                prompt=task['prompt'],model=policy.model,tools=[],max_output_tokens=policy.max_output_tokens,
                reserved_micros=task['reserved_micros'],depends_on=step.depends_on,
                artifact_inputs=step.artifact_inputs,publish_artifact=step.publish_artifact))
    return gate.params.dag_approval, dict(organization_id=org,department_id=dept,execution_id=execution,
        workflow_id=wf['id'],revision=wf['revision'],author=author,initiator=item['initiator_id'],
        policy_sha256=item['policy_sha256'],definition_sha256=item['definition_sha256'],step=key,
        machine_size=definition.settings.machine_size,outputs=outputs,actions=actions)


def ancestors(definition,step):
    graph = {s.key:s.depends_on for s in definition.steps}
    pending, seen = list(step.depends_on),set()
    while pending:
        key = pending.pop()
        if key not in seen:
            seen.add(key)
            pending.extend(graph[key])
    return seen


def require_reviews(cursor,item,step,definition,policy):
    previous = ancestors(definition,step)
    for gate in definition.steps:
        if not isinstance(gate,Barrier) or gate.key not in previous:
            continue
        rules,data = evidence(cursor,item,gate.key,policy,claimed=True)
        digest = fingerprint(data)
        cursor.execute("""SELECT v.user_id FROM sandbox_runner_reviews r
            JOIN sandbox_runner_votes v USING (organization_id,execution_id,step_key)
            JOIN workflow_step_runs s USING (organization_id,execution_id,step_key)
            WHERE r.organization_id=%s AND r.execution_id=%s AND r.step_key=%s AND r.state='CLAIMED'
            AND s.status='COMPLETED' AND s.task_run_id IS NULL AND v.approved AND v.voted_at<r.expires_at
            AND r.evidence_sha256=%s AND v.evidence_sha256=r.evidence_sha256 FOR SHARE""",
            (item['organization_id'],item['execution_id'],gate.key,digest))
        voters = {r['user_id'] for r in cursor.fetchall()}
        count = 0
        for user in voters:
            try:
                count += int(eligible(cursor,rules,data,user))
            except PermissionError:
                continue
        _require(count>=rules.quorum)


def open_review(cursor,item,gate,policy):
    org, execution = item['organization_id'],item['execution_id']
    cursor.execute("""UPDATE workflow_executions SET status='WAITING_APPROVAL'
        WHERE organization_id=%s AND id=%s AND status IN ('QUEUED','RUNNING')""",(org,execution))
    _require(cursor.rowcount==1)
    cursor.execute("""UPDATE workflow_step_runs SET status='WAITING_APPROVAL'
        WHERE organization_id=%s AND execution_id=%s AND step_key=%s AND status='PENDING'
        AND task_run_id IS NULL""",(org,execution,gate.key))
    _require(cursor.rowcount==1)
    rules, data = evidence(cursor,item,gate.key,policy)
    expires = PostgresRunnerJournal.now(cursor)+rules.timeout_seconds
    cursor.execute("""INSERT INTO sandbox_runner_reviews
        (organization_id,execution_id,step_key,expires_at,state,evidence_sha256)
        VALUES (%s,%s,%s,%s,'WAITING_APPROVAL',%s)""",(org,execution,gate.key,expires,fingerprint(data)))


def eligible(cursor,rules,data,user,selected=None):
    actor = load_actor(cursor,data['organization_id'],user,selected_department=selected)
    return (actor.departments.get(data['department_id']) in {RANK[r] for r in rules.approver_roles}
            and (rules.mode=='CONTINUATION' or user not in (data['author'],data['initiator'])))


def _close(cursor,store,item,key,state,user=None):
    org, execution = item['organization_id'],item['execution_id']
    now = datetime.now(timezone.utc).isoformat()
    cursor.execute("""UPDATE sandbox_runner_reviews SET state=%s,decided_by=%s
        WHERE organization_id=%s AND execution_id=%s AND step_key=%s AND state='WAITING_APPROVAL'""",
        (state,user,org,execution,key))
    _require(cursor.rowcount==1)
    approved = state=='CLAIMED'
    cursor.execute("""UPDATE workflow_step_runs SET status=%s,completed_at=%s
        WHERE organization_id=%s AND execution_id=%s AND step_key=%s AND status='WAITING_APPROVAL'""",
        ('COMPLETED' if approved else 'FAILED',now,org,execution,key))
    _require(cursor.rowcount==1)
    cursor.execute("""UPDATE workflow_executions SET status=%s,completed_at=%s
        WHERE organization_id=%s AND id=%s AND status='WAITING_APPROVAL'""",
        ('RUNNING' if approved else 'FAILED',None if approved else now,org,execution))
    _require(cursor.rowcount==1)
    if not approved:
        cursor.execute("""SELECT task_id,budget_id FROM sandbox_runner_queue
            WHERE organization_id=%s AND execution_id=%s AND attempt_id IS NULL FOR UPDATE""",(org,execution))
        for task in cursor.fetchall():
            cursor.execute("""UPDATE hosted_model_requests SET state='SETTLED',charged_micros=0
                WHERE organization_id=%s AND execution_id=%s AND task_id=%s AND id=%s AND state='RESERVED'""",
                (org,execution,task['task_id'],task['budget_id']))
            _require(cursor.rowcount==1)
            cursor.execute("""UPDATE task_runs SET status='CANCELLED',ended_at=%s
                WHERE organization_id=%s AND run_id=%s AND status='QUEUED'""",(now,org,task['task_id']))
            _require(cursor.rowcount==1)
        cursor.execute("""UPDATE workflow_step_runs SET status='SKIPPED',completed_at=%s
            WHERE organization_id=%s AND execution_id=%s AND status='PENDING'""",(now,org,execution))
    store._insert_audit(cursor,org,'runner.review.closed',user or 'system','execution',execution,
                        dict(step=key,state=state))
    return now


def expire_reviews(cursor,store):
    org = store.config.organization_id
    cursor.execute("""SELECT s.*,r.step_key FROM sandbox_runner_reviews r
        JOIN sandbox_runner_submissions s USING (organization_id,execution_id)
        WHERE r.organization_id=%s AND s.recovery_epoch=%s AND r.state='WAITING_APPROVAL'
        AND r.expires_at<=%s ORDER BY r.expires_at LIMIT 32 FOR UPDATE""",
        (org,store.config.recovery_epoch,PostgresRunnerJournal.now(cursor)))
    for item in cursor.fetchall():
        _close(cursor,store,item,item['step_key'],'TIMED_OUT')


def review(store,actor,oidc,execution,key,vote=None):
    org,user = actor.organization_id,actor.user_id
    _require(org==store.config.organization_id and user and not actor.service)
    policy, profiles = current_policy(org)
    with store.transaction(org) as cursor:
        cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE',(org,org))
        cursor.execute("""SELECT s.*,r.expires_at,r.evidence_sha256 FROM sandbox_runner_reviews r
            JOIN sandbox_runner_submissions s USING (organization_id,execution_id)
            WHERE r.organization_id=%s AND r.execution_id=%s AND r.step_key=%s
            AND r.state='WAITING_APPROVAL' AND s.recovery_epoch=%s AND s.identity_sha256=%s FOR UPDATE""",
            (org,execution,key,store.config.recovery_epoch,oidc))
        item = cursor.fetchone()
        _require(item)
        rules,data = evidence(cursor,item,key,policy)
        digest = fingerprint(data)
        _require(digest==item['evidence_sha256'] and eligible(cursor,rules,data,user,actor.selected_department))
        now = PostgresRunnerJournal.now(cursor)
        if now>=item['expires_at']:
            _close(cursor,store,item,key,'TIMED_OUT')
            return dict(state='TIMED_OUT')
        if vote is None:
            return dict(state='WAITING_APPROVAL',evidence=data,evidence_sha256=digest,
                        expires_at=item['expires_at'],policy=rules.model_dump())
        _require(vote.evidence_sha256==digest and type(vote.approved) is bool)
        cursor.execute("""INSERT INTO sandbox_runner_votes
            (organization_id,execution_id,step_key,user_id,approved,voted_at,evidence_sha256)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",(org,execution,key,user,vote.approved,now,digest))
        _require(cursor.rowcount==1)
        store._insert_audit(cursor,org,'runner.review.vote',user,'execution',execution,
                            dict(step=key,approved=vote.approved,evidence_sha256=digest))
        if not vote.approved:
            _close(cursor,store,item,key,'REJECTED',user)
            return dict(state='REJECTED')
        cursor.execute("""SELECT user_id FROM sandbox_runner_votes WHERE organization_id=%s AND execution_id=%s
            AND step_key=%s AND approved AND evidence_sha256=%s""",(org,execution,key,digest))
        count = 0
        for row in cursor.fetchall():
            try:
                count += int(eligible(cursor,rules,data,row['user_id']))
            except PermissionError:
                continue
        if PostgresRunnerJournal.now(cursor)>=item['expires_at']:
            _close(cursor,store,item,key,'TIMED_OUT')
            return dict(state='TIMED_OUT')
        if count<rules.quorum:
            return dict(state='WAITING_APPROVAL',votes=count)
        from .runner_results import _advance
        stamp = _close(cursor,store,item,key,'CLAIMED',user)
        _advance(cursor,item,policy,profiles,stamp)
        return dict(state='CLAIMED')

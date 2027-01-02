"""Scoped metadata only. Exact evidence requires a fresh individual review."""
import json

from workflows.runner_pilot import Barrier, current_policy, fingerprint, parse_workflow
from .postgres_identity import load_actor
from .runner_postgres import PostgresRunnerJournal
from .runner_reviews import eligible
from .runner_submissions import _identity, _require


def inbox(store,actor,oidc,dept,view,after,execution):
    org,user = actor.organization_id,actor.user_id
    _require(org==store.config.organization_id and user and not actor.service)
    policy,_ = current_policy(org)
    states = ['WAITING_APPROVAL'] if view=='pending' else ['CLAIMED','REJECTED','TIMED_OUT']
    with store.transaction(org) as cursor:
        current = load_actor(cursor,org,user,selected_department=actor.selected_department)
        current.require(dept,2)
        _identity(cursor,org,policy,store.config.recovery_epoch,oidc)
        cursor.execute("""SELECT r.*,s.workflow_id,s.workflow_revision,s.initiator_id,s.definition_sha256,
            v.snapshot_json,v.actor_id,x.total_cost_usd FROM sandbox_runner_reviews r
            JOIN sandbox_runner_submissions s USING (organization_id,execution_id)
            JOIN workflow_revisions v ON v.organization_id=s.organization_id AND v.workflow_id=s.workflow_id
                AND v.revision=s.workflow_revision
            JOIN workflow_executions x ON x.organization_id=s.organization_id AND x.id=s.execution_id
            WHERE s.organization_id=%s AND s.department_id=%s AND x.department_id=%s
              AND s.identity_sha256=%s AND s.recovery_epoch=%s AND r.state=ANY(%s)
              AND (%s='' OR r.execution_id=%s)
              AND r.evidence_sha256>%s
            ORDER BY r.evidence_sha256 LIMIT 26""",
            (org,dept,dept,oidc,store.config.recovery_epoch,states,execution,execution,after))
        rows = cursor.fetchall()
        now = PostgresRunnerJournal.now(cursor)
        result = []
        for row in rows[:25]:
            snapshot = json.loads(row['snapshot_json'])
            if (snapshot['department_id']!=dept or fingerprint(snapshot['definition_json'])!=row['definition_sha256']
                    or (view=='pending' and row['expires_at']<=now)):
                continue
            definition = parse_workflow(snapshot['definition_json'])
            step = next((s for s in definition.steps if isinstance(s,Barrier) and s.key==row['step_key']),None)
            if not step:
                continue
            rules = step.params.dag_approval
            scope = dict(organization_id=org,department_id=dept,author=row['actor_id'],initiator=row['initiator_id'])
            if not eligible(cursor,rules,scope,user,actor.selected_department):
                continue
            cursor.execute("""SELECT user_id,approved,voted_at FROM sandbox_runner_votes
                WHERE organization_id=%s AND execution_id=%s AND step_key=%s AND evidence_sha256=%s""",
                (org,row['execution_id'],step.key,row['evidence_sha256']))
            votes = cursor.fetchall()
            mine = next(('APPROVED' if v['approved'] else 'REJECTED' for v in votes if v['user_id']==user),None)
            status = {'CLAIMED':'APPROVED','WAITING_APPROVAL':'PENDING'}.get(row['state'],row['state'])
            result.append(dict(id=row['evidence_sha256'],execution_id=row['execution_id'],
                workflow_id=row['workflow_id'],workflow_name=snapshot.get('name') or definition.name or row['workflow_id'],
                step_key=step.key,status=status,my_vote=mine,quorum=rules.quorum,mode=rules.mode,
                approver_roles=rules.approver_roles,expires_at=row['expires_at'],cost_usd=row['total_cost_usd'] or 0,
                decided_at=None if status=='PENDING' else row['expires_at'] if status=='TIMED_OUT' else
                    max((v['voted_at'] for v in votes),default=None),
                approvals=sum(v['approved'] for v in votes),can_decide=status=='PENDING' and not mine,
                outputs=[],omitted_outputs=0,isolated=True))
        return dict(items=result,next_after=rows[24]['evidence_sha256'] if len(rows)>25 else None)

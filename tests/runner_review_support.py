"""Real installed HTTP / PostgreSQL barrier checks, with no agent execution."""
import json

from fastapi.testclient import TestClient
from storage.runner_queue import claim_next, _journal
from storage.runner_submissions import current_input
from storage.runner_postgres import RunnerConflict
import pytest


def check_reviews(store,app,headers):
    org = store.config.organization_id
    with store.transaction(org) as cursor:
        for mode,quorum in [('INDEPENDENT',1),('CONTINUATION',1),('CONTINUATION',2)]:
            workflow = f'gate-{mode}-{quorum}'
            definition = json.dumps(dict(settings=dict(execution_backend='sandbox_runner',runner_version=1),
                steps=[dict(key='review',agent_id='pilot-agent',params=dict(dag_approval=dict(
                    approver_roles=['ORG_ADMIN'],mode=mode,quorum=quorum,timeout_seconds=60))),
                    dict(key='writer',agent_id='pilot-agent',prompt_template='Draft {{input}}',depends_on=['review'])]))
            cursor.execute("""INSERT INTO workflows(organization_id,id,department_id,name,definition_json,is_active,revision)
                VALUES (%s,%s,'dept-org-a','Barrier',%s,1,1)""",(org,workflow,definition))
            cursor.execute("""INSERT INTO workflow_revisions(organization_id,workflow_id,revision,snapshot_json,
                changed_fields_json,actor_id,actor_label,created_at) VALUES (%s,%s,1,%s,'[]','user-org-a',
                'admin','2026-10-01T00:00:00Z')""",(org,workflow,json.dumps(dict(
                    definition_json=definition,department_id='dept-org-a'))))
    with TestClient(app,headers=headers) as client:
        for scenario in ('independent','quorum','timeout','reject','drift','approve'):
            wf = {'independent':'INDEPENDENT-1','quorum':'CONTINUATION-2'}.get(scenario,'CONTINUATION-1')
            prefix = '/api/v1/workflows/gate-'+wf
            assert client.post(prefix+'/playground',json={'input':'brief'}).status_code==409
            response = client.post(prefix+'/execute',json={'input':'brief'})
            assert response.status_code==202,response.text
            assert response.json()['status']=='WAITING_APPROVAL'
            execution = response.json()['id']
            run = '/api/v1/workflows/executions/'+execution
            path = run+'/approvals/review'
            with store.transaction(org) as cursor:
                cursor.execute('SELECT attempt_id FROM sandbox_runner_queue WHERE execution_id=%s',(execution,))
                rows = cursor.fetchall()
                assert len(rows)==1 and rows[0]['attempt_id'] is None
            detail = client.get(path)
            listed = client.get('/api/v1/workflows/dag-approvals',params=dict(
                department_id='dept-org-a',execution_id=execution))
            assert listed.status_code==200 and 'Draft brief' not in listed.text,listed.text
            if scenario=='independent':
                assert listed.json()['items']==[]
                assert detail.status_code==404,detail.text
                assert client.post(run+'/cancel').json()['status']=='CANCELLED'
                continue
            assert detail.status_code==200,detail.text
            evidence = detail.json()['evidence']
            assert listed.json()['items'][0]['id']==detail.json()['evidence_sha256']
            assert evidence['actions'][0]['prompt']=='Draft brief' and len(evidence['actions'])==1
            assert 'Internal rules' not in detail.text
            vote = dict(approved=scenario!='reject',evidence_sha256=detail.json()['evidence_sha256'])
            assert client.post(path,json={**vote,'approved':1}).status_code==422
            assert client.post(path,json={**vote,'evidence_sha256':'0'*64}).status_code==404
            if scenario=='timeout':
                with store.transaction(org) as cursor:
                    cursor.execute('UPDATE sandbox_runner_reviews SET expires_at=1 WHERE execution_id=%s',(execution,))
                assert claim_next(store,installation='site') is None
                assert client.get(run).json()['status']=='FAILED'
            elif scenario=='drift':
                with store.transaction(org) as cursor:
                    cursor.execute("""UPDATE task_runs SET prompt='changed' WHERE run_id IN
                        (SELECT task_id FROM sandbox_runner_queue WHERE execution_id=%s)""",(execution,))
                assert client.post(path,json=vote).status_code==404
                assert client.post(run+'/cancel').json()['status']=='CANCELLED'
            else:
                result = client.post(path,json=vote)
                assert result.status_code==200,result.text
                assert result.json()['state']==dict(quorum='WAITING_APPROVAL',reject='REJECTED',
                                                     approve='CLAIMED')[scenario]
                assert client.post(path,json=vote).status_code==404
                if scenario=='reject':
                    assert client.get(run).json()['status']=='FAILED'
                else:
                    with store.transaction(org) as cursor:
                        cursor.execute('SELECT attempt_id FROM sandbox_runner_queue WHERE execution_id=%s',(execution,))
                        attempt = cursor.fetchone()['attempt_id']
                        assert bool(attempt)==(scenario=='approve')
                        if attempt:
                            owner = _journal(cursor).get(org,attempt)
                            assert current_input(cursor,owner)
                            cursor.execute("""UPDATE sandbox_runner_votes SET approved=FALSE
                                WHERE execution_id=%s""",(execution,))
                            with pytest.raises(RunnerConflict):
                                current_input(cursor,owner)
                    assert client.post(run+'/cancel').json()['status']=='CANCELLED'
            history = client.get('/api/v1/workflows/dag-approvals',params=dict(
                department_id='dept-org-a',execution_id=execution,view='history'))
            assert history.status_code==200 and 'Draft brief' not in history.text
            expected = {'timeout':'TIMED_OUT','reject':'REJECTED','approve':'APPROVED'}.get(scenario)
            assert [r['status'] for r in history.json()['items']]==([expected] if expected else [])
            with store.transaction(org) as cursor:
                cursor.execute('SELECT state,charged_micros FROM hosted_model_requests WHERE execution_id=%s',(execution,))
                rows = cursor.fetchall()
                assert len(rows)==1 and rows[0]['state']=='SETTLED' and rows[0]['charged_micros']==0

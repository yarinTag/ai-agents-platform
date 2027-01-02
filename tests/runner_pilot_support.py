"""Disposable installed v5 API and durable Runner queue. No model or cluster calls."""
import json
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.api.postgres_installation import register
from backend.dependencies import get_db_manager
from backend.security.tokens import create_access_token
from deploy.oidc_profile import profile
from storage.postgres_oidc import PostgresIdentityStore
from storage.runner_postgres import PostgresRunnerJournal, RunnerConflict
from storage.runner_submissions import current_input
from tests.test_runner_admission_policy import _write_profiles
from workflows.runner_admission import configured_runner_profiles
from workflows.runner_pilot import fingerprint


def verify_submission(config, connect, tmp_path, monkeypatch):
    store = PostgresIdentityStore(config, connect=connect)
    org = 'org-a'
    with store.transaction(org) as cursor:
        cursor.execute("""INSERT INTO users (id,organization_id,email,full_name,role,status)
            VALUES ('reviewer',%s,'reviewer@example.invalid','Reviewer','MANAGER','ACTIVE')""",(org,))
        cursor.execute("""INSERT INTO department_members (organization_id,id,department_id,user_id,role)
            VALUES (%s,'review-member','dept-org-a','reviewer','MANAGER')""",(org,))
    previous = profile().digest()
    identity = tmp_path / 'identity.json'
    cfg = json.loads(identity.read_text())
    cfg['subjects']['review-subject'] = 'reviewer'
    cfg['revision'] += 1
    identity.write_text(json.dumps(cfg))
    store.activate_identity(profile(),actor='user-org-a',ticket='review-test',previous=previous)
    path = _write_profiles(tmp_path)
    path.write_text(path.read_text().replace('pilot-cluster-1', 'site'))
    monkeypatch.setenv('PLATFORM_RUNNER_PROFILES_CONFIG', str(path))
    pilot = tmp_path / 'pilot.json'
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    broker = Ed25519PrivateKey.generate()
    from tests.test_internal_inference import policy_pair
    route, _ = policy_pair()
    policy = dict(version='runner.v1', organization_id=org, installation='site', revision=2,
                  model='internal-model', max_request_micros=50000, max_output_tokens=512,
                  broker_public_key=broker.public_key().public_bytes_raw().hex(),
                  inference_sha256=fingerprint(route.model_dump()),artifact_retention_seconds=3600,
                  profiles_sha256=fingerprint(configured_runner_profiles().profiles.model_dump(by_alias=True)))
    pilot.write_text(json.dumps(policy))
    monkeypatch.setenv('PLATFORM_RUNNER_PILOT_CONFIG', str(pilot))
    workflow = dict(name='Review', settings=dict(execution_backend='sandbox_runner', runner_version=1),
                    steps=[dict(key='first', agent_id='pilot-agent', prompt_template='Review {{input}}'),
                           dict(key='after', agent_id='pilot-agent', prompt_template='Second', depends_on=['first'])])
    with store.transaction(org) as cursor:
        cursor.execute("""INSERT INTO agents(organization_id,id,department_id,name,system_prompt,runtime_provider,model)
            VALUES ('org-a','pilot-agent','dept-org-a','Pilot','Internal rules','sandbox_runner','internal-model')""")
        cursor.execute("""INSERT INTO workflows(organization_id,id,department_id,name,definition_json,is_active,revision)
            VALUES ('org-a','pilot-wf','dept-org-a','Pilot',%s,1,1)""", (json.dumps(workflow),))
    app = FastAPI()
    register(app)
    app.dependency_overrides[get_db_manager] = lambda: store
    token = create_access_token(dict(sub='user-org-a', org_id=org, oidc_profile=profile().digest()))
    headers = {'Authorization': 'Bearer ' + token, 'X-Department-ID': 'dept-org-a'}
    with TestClient(app, headers=headers) as client:
        request = dict(agent_id='pilot-agent', prompt='Sensitive content')
        direct = '/api/v1/tasks'
        key = {'Idempotency-Key':'one'}
        reply = client.post(direct, json=request, headers=key)
        assert reply.status_code == 201, reply.text
        assert 'Sensitive content' not in reply.text
        task = reply.json()['id']
        assert client.get(direct + '/' + task).json()['status'] == 'QUEUED'
        assert client.post(direct, json=request, headers=key).json()['id'] == task
        assert client.post(direct, json={**request, 'prompt':'other'}, headers=key).status_code == 409
        assert client.post(direct, json={**request, 'resume':'prior'}).status_code == 422
        assert client.post(direct, json={**request, 'use_queue':False}).status_code == 422
        assert client.post(direct, json={**request, 'agent_id':'agent-a'}).status_code == 409
        runs = []
        for mode in ('execute','playground'):
            url = '/api/v1/workflows/pilot-wf/' + mode
            reply = client.post(url, json={'input':'private'})
            assert reply.status_code == 202, reply.text
            runs.append('/api/v1/workflows/executions/' + reply.json()['id'])
            assert client.get(runs[-1]).json()['status'] == 'QUEUED'
            assert 'private' not in reply.text
            assert client.post(url, json={'input':'secret','tools':['git']}).status_code == 422
        policy['max_request_micros'] = 10**10
        pilot.write_text(json.dumps(policy))
        reply = client.post(direct, json=request)
        assert reply.status_code == 409 and 'budget' in reply.text, reply.text
        policy['max_request_micros'] = 50000
        pilot.write_text(json.dumps(policy))
    with store.transaction(org) as cursor:
        cursor.execute("""SELECT q.*,a.plan_json FROM sandbox_runner_queue q LEFT JOIN sandbox_runner_attempts a
                       USING (organization_id,attempt_id) WHERE q.organization_id='org-a'""")
        rows = cursor.fetchall()
        assert len(rows) == 5 and len([r for r in rows if not r['attempt_id']]) == 2
        assert all(not r['attempt_id'] for r in rows if r['step_key'] == 'after')
        plans = [json.loads(r['plan_json']) for r in rows if r['attempt_id']]
        assert len({p['domain_id'] for p in plans}) == 3 and len({p['environment_id'] for p in plans}) == 3
        cursor.execute("""SELECT sum(reserved_micros) AS amount FROM hosted_model_requests b
                          JOIN sandbox_runner_queue q ON b.id=q.budget_id""")
        assert cursor.fetchone()['amount'] == 250000
        identifier = next(r['attempt_id'] for r in rows if r['task_id'] == task)

    @contextmanager
    def installed():
        with store.transaction(org) as cursor:
            yield cursor.connection

    queue = PostgresRunnerJournal(installed)
    from storage.runner_queue import claim_next, read_claimed_input
    with store.transaction(org) as cursor:
        cursor.execute("""SELECT q.attempt_id FROM sandbox_runner_queue q JOIN sandbox_runner_submissions s
            USING (organization_id,execution_id) WHERE s.kind='playground' AND q.step_key='first'""")
        playground = cursor.fetchone()['attempt_id']
        payload = json.loads(current_input(cursor, queue.get(org, playground)))
        import base64
        configuration = next(part for part in payload['sources'] if part['source']['classification']=='configuration')
        assert json.loads(base64.b64decode(configuration['content_base64']))['tools'] == []
    with TestClient(app, headers=headers) as client:
        for run in runs:
            cancelled = client.post(run + '/cancel')
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()['status'] == 'CANCELLED'
            assert client.post(run + '/cancel').json()['status'] == 'CANCELLED'
    assert claim_next(store, installation='other') is None
    owner = claim_next(store, installation='site')
    assert owner['attempt_id'] == identifier and claim_next(store, installation='site') is None
    from storage.runner_results import BrokerOutcome, finalize, verify_outcome
    from workflows.runner_pilot import current_policy
    import hashlib
    outcome = BrokerOutcome(organization_id=org, installation_id='site', execution_id=task,
        attempt_id=identifier, task_id=task, job_uid='job-1', recovery_epoch=1,
        owner_epoch=owner['owner_epoch'], plan_sha256=owner['plan_sha256'], model=policy['model'],
        result_sha256=hashlib.sha256(b'answer').hexdigest(), input_tokens=10, output_tokens=3,
        charged_micros=500, status='COMPLETED', finished_at=owner['updated_at'])
    signature = broker.sign(outcome.message())
    approved, _ = current_policy(org)
    assert verify_outcome(approved, outcome, signature, 'answer') == outcome
    with pytest.raises(RunnerConflict):
        verify_outcome(approved, outcome, signature, 'changed')
    with pytest.raises(RunnerConflict):
        verify_outcome(approved, outcome.model_copy(update={'charged_micros': 1}), signature, 'answer')
    with pytest.raises(RunnerConflict):
        finalize(store, outcome, signature, 'answer')
    encoded = read_claimed_input(store, attempt_id=identifier, token=owner['claim_token'],
                                 owner_epoch=owner['owner_epoch'])
    from runtime.isolated_inference import request_for
    from storage.runner_inference import finalize_pending
    notice, body = request_for(encoded)
    assert json.loads(notice)['input_sha256'] == hashlib.sha256(encoded).hexdigest()
    assert b'Sensitive content' in body and b'Sensitive content' not in notice
    from storage.runner_inference import infer
    from runner.workload_input_identity import WorkloadInputClaim
    claim = WorkloadInputClaim(organization_id=org,installation_id='site',receiver_id='receiver',
        attempt_id=identifier,plan_sha256=owner['plan_sha256'],namespace_uid='ns',job_uid='job-1',
        pod_name='pilot',pod_uid='pod',node_name='node',peer_sha256='a'*64,owner_epoch=owner['owner_epoch'],
        recovery_epoch=1,start_operation_sha256='b'*64,issued_at=1,expires_at=2)
    with pytest.raises(RunnerConflict):
        infer(store,claim=claim,token=owner['claim_token'],notice=notice,route=route,signer=broker,
              ca=None,certificate=None,key=None)
    with store.transaction(org) as cursor:
        cursor.execute('SELECT 1 FROM sandbox_runner_effects WHERE effect_id=%s',('runner-inference:'+identifier,))
        assert cursor.fetchone() is None
    altered = json.loads(encoded)
    altered['sources'][0]['source']['intended_use'] = 'tools'
    with pytest.raises(ValueError):
        request_for(json.dumps(altered,sort_keys=True,separators=(',',':')).encode())
    with pytest.raises(RunnerConflict):
        finalize_pending(store,identifier)
    from runner.pilot_input import bind_pilot_input
    from storage.artifact_blobs import LocalArtifactBlobs
    args = org, identifier, owner['claim_token'], owner['owner_epoch']
    assembler, sources = bind_pilot_input(queue, LocalArtifactBlobs(tmp_path / 'pilot-blobs'), *args)
    assert assembler.assemble(*args, sources=sources) == encoded
    with pytest.raises(RunnerConflict):
        assembler.assemble(*args, sources=sources[:1])
    with store.transaction(org) as cursor:
        cursor.execute('SELECT inputs_json FROM agent_artifact_inputs WHERE attempt_id=%s', (identifier,))
        inputs = json.loads(cursor.fetchone()['inputs_json'])
        assert inputs['access']['audience'] == ['user-org-a'] and inputs['parents'] == []
        assert 'Sensitive content' not in json.dumps(inputs)
    from tests.runner_review_support import check_reviews
    check_reviews(store,app,headers)
    with store.transaction(org) as cursor:
        payload = json.loads(current_input(cursor, owner))
        assert payload['base'] is None and len(payload['sources']) == 2
        cursor.execute("UPDATE agents SET system_prompt='Changed' WHERE id='pilot-agent'")
    with pytest.raises(RunnerConflict):
        queue.renew(org, identifier, owner['claim_token'], owner['owner_epoch'], 30)
    with TestClient(app, headers=headers) as client:
        assert client.post(direct + '/' + task + '/cancel').json()['status'] == 'CANCELLING'
    with store.transaction(org) as cursor:
        cursor.execute("""SELECT sum(reserved_micros) AS amount FROM hosted_model_requests b
                          JOIN sandbox_runner_queue q ON b.id=q.budget_id WHERE b.state='RESERVED'""")
        assert cursor.fetchone()['amount'] == 50000
    from tests.runner_transfer_support import check_transfer
    check_transfer(store,app,headers,queue,broker,tmp_path)

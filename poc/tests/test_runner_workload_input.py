"""Attested workload input contracts and offline Kubernetes ownership comparisons."""
from copy import deepcopy
import hashlib
import os
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient

from governance.sandbox_manifests import build_sandbox_bundle
from poc.tests.kubernetes_https_support import authority_certificate
from poc.tests.test_runner_input_delivery import delivery, make_receiver
from poc.tests.test_runner_prepared_input import payload
from runner.engine_start_evidence import EngineStartObservation, sign_engine_start, verify_engine_start
from runner.input_delivery import CompletedInputDelivery
from runner.input_delivery_http import RunnerWorkloadInputClient, workload_input_router
from runner.kubernetes_protocol import ClusterConnection, bind_manifest
from runner.kubernetes_workload import verify_workload_objects
from runner.models import OwnedResource
from runner.workload_input_broker import RunnerWorkloadInputBroker
from runner.workload_input_identity import (WORKLOAD_INPUT_PATH, WORKLOAD_PROOF_HEADER, WorkloadInputClaim,
    WorkloadInputDenied, decode_workload_proof, encode_workload_proof, sign_workload, verify_workload)

PEER = 'spiffe://runner.example/workloads/pod-one'


@pytest.fixture
def workload(delivery):
    _, _, binding = delivery
    now = int(time.time())
    return WorkloadInputClaim(organization_id=binding.organization_id, installation_id=binding.installation_id,
        receiver_id=binding.receiver_id, attempt_id=binding.attempt_id, plan_sha256=binding.plan_sha256,
        namespace_uid=binding.namespace_uid, job_uid='job-one', pod_name='agent-x1', pod_uid='pod-one',
        node_name='kata-node-a', peer_sha256=hashlib.sha256(PEER.encode()).hexdigest(), owner_epoch=binding.owner_epoch,
        recovery_epoch=binding.recovery_epoch, start_operation_sha256='b' * 64, issued_at=now, expires_at=now + 30)


def test_workload_proof_is_bound_to_exact_peer_audience_expiry_and_attester(workload):
    attester = Ed25519PrivateKey.generate()
    proof = sign_workload(workload, attester)
    proof = decode_workload_proof(encode_workload_proof(proof))
    assert verify_workload(proof, attester.public_key(), PEER, workload.receiver_id, now=workload.issued_at) == workload
    with pytest.raises(WorkloadInputDenied, match='PROOF_OUTSIDE_SCOPE'):
        verify_workload(proof, attester.public_key(), PEER + '-other', workload.receiver_id, now=workload.issued_at)
    with pytest.raises(WorkloadInputDenied, match='PROOF_OUTSIDE_SCOPE'):
        verify_workload(proof, attester.public_key(), PEER, 'another-broker', now=workload.issued_at)
    with pytest.raises(WorkloadInputDenied, match='PROOF_OUTSIDE_SCOPE'):
        verify_workload(proof, attester.public_key(), PEER, workload.receiver_id, now=workload.expires_at)
    changed = proof.model_copy(update={'claim': workload.model_copy(update={'pod_uid': 'pod-two'})})
    with pytest.raises(WorkloadInputDenied, match='SIGNATURE_DENIED'):
        verify_workload(changed, attester.public_key(), PEER, workload.receiver_id, now=workload.issued_at)


class RecordedWorkload:
    def __init__(self, plan, claim):
        bundle = build_sandbox_bundle(plan.profile, plan.attempt)
        ns, *_, job = bundle
        ns_name = ns['metadata']['name']
        uids = (claim.namespace_uid, 'service-uid', 'policy-uid', 'quota-uid', claim.job_uid)
        self.owned = tuple(OwnedResource(kind=item['kind'], name=item['metadata']['name'], uid=uid)
                           for item, uid in zip(bundle, uids, strict=True))
        bind_manifest(ns, plan)
        bind_manifest(job, plan, claim.namespace_uid)
        ns['metadata']['uid'], job['metadata']['uid'] = claim.namespace_uid, claim.job_uid
        ns['status'] = {'phase': 'Active'}
        template = job['spec']['template']
        self.pod = {'kind': 'Pod', 'apiVersion': 'v1', 'status': {'phase': 'Running'}, 'spec': deepcopy(template['spec']),
                    'metadata': {**deepcopy(template['metadata']), 'namespace': ns_name,
                        'name': claim.pod_name, 'uid': claim.pod_uid,
                        'ownerReferences': [{'apiVersion': 'batch/v1', 'kind': 'Job',
                            'uid': claim.job_uid, 'name': 'agent', 'controller': True}]}}
        self.pod['spec']['nodeName'] = claim.node_name
        self.job = job
        self.paths = {f'/api/v1/namespaces/{ns_name}': ns, f'/apis/batch/v1/namespaces/{ns_name}/jobs/agent': job}

    def get(self, path):
        return self.paths[path]

    def workload_pod(self, name):
        assert name == self.pod['metadata']['name']
        return self.pod


def test_owned_workload_observation_requires_exact_namespace_job_and_pod(delivery, workload):
    plan, _, _ = delivery
    reader = RecordedWorkload(plan, workload)
    assert verify_workload_objects(reader, plan, reader.owned, workload) is True


def test_workload_accepts_api_defaults_and_equivalent_resource_quantities(delivery, workload):
    plan, _, _ = delivery
    reader = RecordedWorkload(plan, workload)
    for spec in (reader.pod['spec'], reader.job['spec']['template']['spec']):
        container, = spec['containers']
        container.update(terminationMessagePath='/dev/termination-log', terminationMessagePolicy='File')
        container['resources']['limits']['memory'] = str(plan.profile.memory_mib * 1024 ** 2)
        del spec['hostNetwork']
    assert verify_workload_objects(reader, plan, reader.owned, workload) is True


@pytest.mark.parametrize('object_kind', ['pod', 'job-template'])
@pytest.mark.parametrize('change', [
    {'command': ['/unused']},
    {'args': ['unused']},
    {'env': [{'name': 'HOME', 'value': '/elsewhere'}]},
    {'lifecycle': {'preStop': {'sleep': {'seconds': 1}}}},
    {'imagePullPolicy': 'Never'},
    {'resources': {'limits': {'memory': '1Mi'}, 'requests': {'memory': '1Mi'}}},
    {'terminationMessagePath': '/tmp/log'},
], ids=['command', 'args', 'environment', 'lifecycle', 'pull-policy', 'resources', 'termination-path'])
def test_workload_rejects_container_drift_in_pod_or_job_template(delivery, workload, object_kind, change):
    plan, _, _ = delivery
    reader = RecordedWorkload(plan, workload)
    spec = reader.pod['spec'] if object_kind == 'pod' else reader.job['spec']['template']['spec']
    spec['containers'][0].update(change)
    with pytest.raises(WorkloadInputDenied, match='WORKLOAD_INPUT_POD_PLACEMENT_MISMATCH'):
        verify_workload_objects(reader, plan, reader.owned, workload)


@pytest.mark.parametrize('change', [
    {'shareProcessNamespace': True},
    {'enableServiceLinks': True},
    {'securityContext': {'runAsNonRoot': 1}},
    {'restartPolicy': 'OnFailure'},
    {'resources': {'limits': {'cpu': '2'}}},
], ids=['shared-processes', 'service-links', 'security-context', 'restart-policy', 'pod-resources'])
def test_workload_rejects_pod_settings_outside_plan(delivery, workload, change):
    plan, _, _ = delivery
    reader = RecordedWorkload(plan, workload)
    reader.pod['spec'].update(change)
    with pytest.raises(WorkloadInputDenied, match='WORKLOAD_INPUT_POD_PLACEMENT_MISMATCH'):
        verify_workload_objects(reader, plan, reader.owned, workload)


def test_engine_start_signature_binds_input_and_expires(delivery, workload):
    _, _, binding = delivery
    monitor = Ed25519PrivateKey.generate()
    now = workload.issued_at
    observation = EngineStartObservation(workload=workload, consumed_input_sha256=binding.input_sha256,
        container_id='containerd://agent-one', started_at=now, observed_at=now)
    proof = sign_engine_start(observation, monitor)
    assert verify_engine_start(proof, monitor.public_key(), now=now) == observation
    changed = proof.model_copy(update={'observation': observation.model_copy(update={'container_id': 'containerd://other'})})
    with pytest.raises(WorkloadInputDenied, match='ENGINE_START_SIGNATURE_DENIED'):
        verify_engine_start(changed, monitor.public_key(), now=now)
    with pytest.raises(WorkloadInputDenied, match='ENGINE_START_SIGNATURE_DENIED'):
        verify_engine_start(proof, Ed25519PrivateKey.generate().public_key(), now=now)
    with pytest.raises(WorkloadInputDenied, match='ENGINE_START_OBSERVATION_OUTSIDE_SCOPE'):
        verify_engine_start(proof, monitor.public_key(), now=now + 30)


def test_engine_start_observation_requires_the_exact_live_container(delivery, workload):
    plan, _, _ = delivery
    reader = RecordedWorkload(plan, workload)
    container_id = 'containerd://agent-one'
    with pytest.raises(WorkloadInputDenied, match='ENGINE_START_CONTAINER_MISMATCH'):
        verify_workload_objects(reader, plan, reader.owned, workload, container_id=container_id)
    status = {'name': 'agent', 'containerID': container_id, 'started': True, 'restartCount': 0,
              'state': {'running': {'startedAt': '2026-01-01T00:00:00Z'}}}
    reader.pod['status']['containerStatuses'] = [status]
    assert verify_workload_objects(reader, plan, reader.owned, workload, container_id=container_id) is True
    status['restartCount'] = 1
    with pytest.raises(WorkloadInputDenied, match='ENGINE_START_CONTAINER_MISMATCH'):
        verify_workload_objects(reader, plan, reader.owned, workload, container_id=container_id)


@pytest.mark.parametrize('change', ['uid', 'parent', 'pod-terminating', 'node', 'runtime', 'token',
                                    'projected-volume', 'privileged', 'terminal-job', 'parallel-job'])
def test_workload_drift_blocks_broker_observation(delivery, workload, change):
    plan, _, _ = delivery
    reader = RecordedWorkload(plan, workload)
    metadata, spec = reader.pod['metadata'], reader.pod['spec']
    if change == 'uid':
        metadata['uid'] = 'replacement'
    elif change == 'parent':
        metadata['ownerReferences'][0]['uid'] = 'other-job'
    elif change == 'pod-terminating':
        metadata['deletionTimestamp'] = '2026-01-01T00:00:00Z'
    elif change == 'node':
        spec['nodeName'] = 'another-worker'
    elif change == 'runtime':
        spec['runtimeClassName'] = 'non-approved'
    elif change == 'token':
        spec['automountServiceAccountToken'] = True
    elif change == 'projected-volume':
        spec['volumes'].append({'name': 'other', 'projected': {'sources': []}})
    elif change == 'privileged':
        spec['containers'][0]['securityContext']['privileged'] = True
    elif change == 'terminal-job':
        reader.job['status'] = {'conditions': [{'type': 'FailureTarget', 'status': 'True'}]}
    elif change == 'parallel-job':
        reader.job['spec']['parallelism'] = 2
    with pytest.raises(WorkloadInputDenied):
        verify_workload_objects(reader, plan, reader.owned, workload)


def test_workload_route_ignores_client_peer_headers(tmp_path, delivery, workload):
    receiver, _, seen, _ = make_receiver(tmp_path, delivery)
    attester = Ed25519PrivateKey.generate()
    broker = RunnerWorkloadInputBroker(receiver, attester.public_key(), lambda *_: pytest.fail('unexpected authority lookup'),
                                       lambda *_: pytest.fail('unexpected Kubernetes lookup'))
    app = FastAPI()
    app.include_router(workload_input_router(broker, lambda _: 'untrusted-peer'))
    with TestClient(app) as client:
        response = client.post(WORKLOAD_INPUT_PATH,
            headers={WORKLOAD_PROOF_HEADER: encode_workload_proof(sign_workload(workload, attester)), 'X-Verified-Peer': PEER})
    assert response.status_code == 403 and not seen


def test_bootstrap_rejects_another_plan_before_opening_transport(tmp_path, delivery, workload):
    plan, _, _ = delivery
    key, certificate = authority_certificate()
    ca_pem = certificate.public_bytes(serialization.Encoding.PEM)
    cert_file, key_file = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    cert_file.write_bytes(ca_pem)
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    connection = ClusterConnection(server='https://receiver.invalid', ca_pem=ca_pem.decode())
    client = RunnerWorkloadInputClient(connection, workload.receiver_id, str(cert_file), str(key_file))
    proof = sign_workload(workload, Ed25519PrivateKey.generate())
    with pytest.raises(WorkloadInputDenied, match='OUTSIDE_TRUSTED_PLAN'):
        client.fetch(plan.model_copy(update={'environment_id': 'different'}), workload.installation_id, proof)


@pytest.mark.skipif(os.name != 'posix', reason='durable capsule storage uses POSIX descriptor-relative I/O')
def test_attested_read_reopens_durable_capsule_and_denies_revoked_sources(tmp_path, delivery, workload):
    plan, body, binding = delivery
    receiver, _, _, _ = make_receiver(tmp_path, delivery)
    receipt = receiver.receive('approved-mtls-peer', binding, body)
    stored = CompletedInputDelivery(binding=binding, readback=receipt, dispatched_at=receipt.verified_at)
    reader = RecordedWorkload(plan, workload)
    attester = Ed25519PrivateKey.generate()
    proof = sign_workload(workload, attester)
    revoked = False

    def resolver(claim, inventory=None):
        assert claim == workload
        if inventory is not None and revoked:
            raise PermissionError('revoked source')
        return plan, reader.owned, stored

    broker = RunnerWorkloadInputBroker(receiver, attester.public_key(), resolver,
        lambda plan, owned, claim: verify_workload_objects(reader, plan, owned, claim))
    app = FastAPI()
    app.include_router(workload_input_router(broker, lambda _: PEER))
    headers = {WORKLOAD_PROOF_HEADER: encode_workload_proof(proof)}
    with TestClient(app) as client:
        assert client.post(WORKLOAD_INPUT_PATH, headers=headers).content == body
        revoked = True
        blocked = client.post(WORKLOAD_INPUT_PATH, headers=headers)
        assert blocked.status_code == 403 and body not in blocked.content

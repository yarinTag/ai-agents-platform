"""Unexecuted actual PostgreSQL/file input inventory and checksum contracts."""
import hashlib
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from governance.sandbox_manifests import build_sandbox_bundle
from runner.engine_start_evidence import EngineStartObservation, sign_engine_start, verify_engine_start
from runner.input_delivery import CompletedInputDelivery
from runner.input_receiver import InputCapsuleBlobs, RunnerInputReceiver
from runner.input_payload import encode_input_payload
from runner.kubernetes_inspect import Inspection
from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError, bind_manifest
from runner.models import RunnerPlan
from runner.provisioning import PostgresClusterProvisioner
from runner.readiness import ReadyEvidence, connection_sha256
from runner.starting import PostgresClusterStarter
from runner.workload_input_identity import WorkloadInputClaim, WorkloadInputDenied
from storage.artifact_input_assembly import PostgresArtifactInputAssembler
from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_cluster_receipts import PostgresClusterCreateReceipts
from storage.runner_input_dispatch import commit_dispatch, current_binding, destination_resolver, effect_id, readiness_input_resolver
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_operations import PostgresRunnerOperations
from storage.runner_postgres_effects import PostgresRunnerEffects
from storage.runner_ready import RunnerReadyTrust, record_verified_ready
from storage.runner_running import check_running_candidate, record_running
from storage.runner_workload_input import workload_input_resolver
from poc.tests.kubernetes_https_support import tls_error_server
from poc.tests.test_runner_cluster_receipts import resource
from poc.tests.test_runner_postgres import journal, plan
from poc.tests.test_artifact_postgres import artifacts, args
from poc.tests.test_artifact_access import secured, bind, publish
from poc.tests.test_runner_postgres import owned
from poc.tests.test_runner_input_payload import SOURCE
from poc.tests.test_runner_readiness import acceptance


def prepared(secured, journal, *, bind_inventory=True, bound_sources=None):
    candidate = plan()
    sources = [dict(source=SOURCE, content=b'opaque task request')]
    body = encode_input_payload(candidate, 'install-a', sources, None)
    definition = candidate.model_copy(update={'input_sha256': hashlib.sha256(body).hexdigest()})
    journal.register_installation('org-a', 'install-a')
    journal.create(definition, 'install-a', 'execution-a')
    owner = journal.claim('org-a', definition.attempt.attempt_id, 1, 30)
    with journal.transaction('org-a') as cursor:
        cursor.execute('INSERT INTO test_source_authority VALUES (%s,%s,TRUE)',
                       ('user-a', SOURCE['resource_id']))
    if bind_inventory:
        bind(secured, owner, sources=[SOURCE] if bound_sources is None else bound_sources)
    return owner, sources, body


def test_exact_tracked_input_bytes_match_persisted_plan_checksum(secured, journal):
    owner, sources, expected = prepared(secured, journal)
    result = PostgresArtifactInputAssembler(secured).assemble(*args(owner), sources=sources)
    assert result == expected
    assert json.loads(result)['base'] is None


def test_changed_bytes_or_omitted_source_cannot_use_planned_checksum(secured, journal):
    owner, sources, _ = prepared(secured, journal)
    assembler = PostgresArtifactInputAssembler(secured)
    for supplied in ([], [dict(source=SOURCE, content=b'tampered')]):
        with pytest.raises(RunnerConflict, match='checksum'):
            assembler.assemble(*args(owner), sources=supplied)


def test_untracked_source_cannot_be_added_even_with_a_matching_body_checksum(secured, journal):
    owner, sources, _ = prepared(secured, journal, bound_sources=[])
    with pytest.raises(RunnerConflict, match='inventory'):
        PostgresArtifactInputAssembler(secured).assemble(*args(owner), sources=sources)


def test_missing_bound_inventory_is_not_inferred_from_content(secured, journal):
    owner, sources, _ = prepared(secured, journal, bind_inventory=False)
    with pytest.raises(RunnerConflict, match='inventory'):
        PostgresArtifactInputAssembler(secured).assemble(*args(owner), sources=sources)


def test_current_source_revocation_denies_assembly(secured, journal):
    owner, sources, _ = prepared(secured, journal)
    with journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=FALSE')
    with pytest.raises(PermissionError):
        PostgresArtifactInputAssembler(secured).assemble(*args(owner), sources=sources)


def provisioning(journal, owner):
    definition = RunnerPlan.model_validate_json(owner['plan_json'])
    operations = PostgresRunnerOperations(journal)
    op = operations.begin(*args(owner), owner['revision'], 'Provision')
    gate = PostgresClusterCreateAuthority(journal, definition, owner['claim_token'], owner['owner_epoch'],
                                          op['operation_token'], lambda *_: True)
    return gate


def acknowledge_prerequisites(gate):
    receipts = PostgresClusterCreateReceipts(gate)
    for kind in PostgresClusterProvisioner.KINDS:
        namespace_uid = None if kind == 'Namespace' else resource(gate).uid
        digest = hashlib.sha256(kind.encode()).hexdigest()
        assert gate(gate.plan.fingerprint(), 'create', kind, digest, namespace_uid) is True
        receipts.acknowledge(digest, resource(gate, kind))


def test_preparing_copy_rechecks_live_source_and_does_not_change_attempt_state(secured, journal, tmp_path):
    owner, sources, expected = prepared(secured, journal)
    gate = provisioning(journal, owner)
    provisioner = PostgresClusterProvisioner(gate, ClusterConnection(server='https://cluster.invalid',
        ca_pem='Unopened during host input preparation'), lambda: pytest.fail('Kubernetes access during staging'))
    assembler = PostgresArtifactInputAssembler(secured)
    with pytest.raises(RunnerConflict, match='acknowledged prerequisites'):
        provisioner.prepare_input(assembler, tmp_path, sources=sources)
    acknowledge_prerequisites(gate)
    before = journal.get('org-a', owner['attempt_id'])
    with provisioner.prepare_input(assembler, tmp_path, sources=sources) as staged:
        assert staged.verify().size == len(expected)
        with journal.transaction('org-a') as cursor:
            cursor.execute('UPDATE test_source_authority SET allowed=FALSE')
        with pytest.raises(PermissionError):
            staged.verify()
        assert journal.get('org-a', owner['attempt_id']) == before


def test_destination_and_workload_check_current_dispatch_and_sources(secured, journal, tmp_path, tls_error_server):
    owner, sources, expected = prepared(secured, journal)
    gate = provisioning(journal, owner)
    definition = gate.plan
    acknowledge_prerequisites(gate)
    org, attempt, token, epoch = args(owner)
    assembler = PostgresArtifactInputAssembler(secured)
    root = tmp_path / 'receiver'
    root.mkdir(mode=0o700)
    receiver_signer = Ed25519PrivateKey.generate()
    receiver = RunnerInputReceiver('receiver-a', InputCapsuleBlobs(root), bytes(64), receiver_signer,
        destination_resolver(assembler, lambda cursor, peer, row, binding: peer == 'runner-a'))
    with journal.transaction(org) as cursor:
        row, _ = journal.locked_attempt(cursor, org, attempt)
        binding = current_binding(row, definition, 'receiver-a', len(expected))
        dispatched_at = commit_dispatch(journal, cursor, row, binding)
    with pytest.raises(RunnerConflict, match='no replay'):
        with journal.transaction(org) as cursor:
            row, _ = journal.locked_attempt(cursor, org, attempt)
            commit_dispatch(journal, cursor, row, binding)
    with pytest.raises(PermissionError):
        receiver.receive('another-peer', binding, expected)
    with pytest.raises(RunnerConflict, match='attempt binding'):
        receiver.receive('runner-a', binding.model_copy(update={'namespace_uid': 'another-uid'}), expected)
    with journal.transaction(org) as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=FALSE')
    with pytest.raises(PermissionError):
        receiver.receive('runner-a', binding, expected)
    assert not list(root.iterdir())
    with journal.transaction(org) as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=TRUE')
    proof = receiver.receive('runner-a', binding, expected)
    delivery = CompletedInputDelivery(binding=binding, readback=proof, dispatched_at=dispatched_at)
    PostgresRunnerEffects(journal).settle(org, attempt, token, epoch, effect_id(attempt), 'SUCCEEDED', delivery.model_dump())
    with pytest.raises(RunnerConflict, match='dispatch claim'):
        receiver.receive('runner-a', binding, expected)
    assert journal.get(org, attempt)['state'] == 'Preparing'

    installation_signer = Ed25519PrivateKey.generate()
    trust = RunnerReadyTrust(installation_signer.public_key(), receiver_signer.public_key(), assembler)
    resolve_ready = readiness_input_resolver(assembler, lambda cursor, peer, row, candidate: peer == 'runner-a')
    challenge = hashlib.sha256(b'isolated refresh test').hexdigest()
    with pytest.raises(PermissionError):
        receiver.observe_ready_input('another-peer', binding, challenge, resolve_ready)
    observation = receiver.observe_ready_input('runner-a', binding, challenge, resolve_ready)
    server, ca_pem = tls_error_server
    connection = ClusterConnection(server=server.endpoint, ca_pem=ca_pem)
    approved_cluster = connection_sha256(connection)
    approval = acceptance(definition, binding, installation_signer, trust.receiver_key, observation.observed_at,
                          cluster_connection_sha256=approved_cluster)
    with journal.transaction(org) as cursor:
        # Exercises DB settlement with isolated evidence. Live guard reads belong to mark_ready.
        row, _ = journal.locked_attempt(cursor, org, attempt)
        resources = tuple(resource(gate, kind) for kind in gate.ORDER[:-1])
        evidence = ReadyEvidence(plan_sha256=definition.fingerprint(), owner_epoch=epoch,
            recovery_epoch=binding.recovery_epoch, resources=resources, installation=approval,
            input_observation=observation, prepared_revision=row['revision'],
            preparation_started_at=observation.observed_at,
            expires_at=min(row['lease_until'], observation.observed_at + approval.claims.observation_max_age_seconds))
        record_verified_ready(journal, cursor, row, definition, resources, evidence, trust)
    row = journal.get(org, attempt)
    monitor = Ed25519PrivateKey.generate()
    starter = PostgresClusterStarter(journal, connection, lambda: 'isolated-token', lambda *_: True,
                                     trust, monitor_key=monitor.public_key())
    with pytest.raises(ClusterTransportError, match='CLUSTER_READ_REJECTED'):
        starter.start(org, attempt, token, epoch, row['revision'])
    assert journal.get(org, attempt) == row and server.mutations == []
    operations = PostgresRunnerOperations(journal)
    with journal.transaction(org) as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=FALSE')
    with pytest.raises(PermissionError):
        operations.begin(org, attempt, token, epoch, row['revision'], 'Start', ready_trust=trust)
    assert journal.get(org, attempt)['revision'] == row['revision']
    with journal.transaction(org) as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=TRUE')
    started = operations.begin(org, attempt, token, epoch, row['revision'], 'Start', ready_trust=trust)
    start_gate = PostgresClusterCreateAuthority(journal, definition, token, epoch, started['operation_token'],
                                              lambda *_: True, ready_trust=trust)
    job, namespace = resource(start_gate, 'Job'), resource(start_gate)
    start_digest = hashlib.sha256(b'authorized Job fixture').hexdigest()
    with journal.transaction(org) as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=FALSE')
    with pytest.raises(PermissionError):
        start_gate(definition.fingerprint(), 'create', 'Job', start_digest, namespace.uid,
                   cluster_connection_sha256=approval.claims.cluster_connection_sha256)
    with journal.transaction(org) as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=TRUE')
    with pytest.raises(RunnerConflict, match='approved cluster'):
        start_gate(definition.fingerprint(), 'create', 'Job', start_digest, namespace.uid,
                   cluster_connection_sha256='0' * 64)
    assert start_gate(definition.fingerprint(), 'create', 'Job', start_digest, namespace.uid,
                      cluster_connection_sha256=approval.claims.cluster_connection_sha256)
    with pytest.raises(RunnerConflict, match='durable dispatch'):
        operations.finish(org, attempt, started['operation_token'], outcome='NOT_DISPATCHED')
    requests = len(server.observed)
    with pytest.raises(RunnerConflict, match='acknowledged resource inventory'):
        starter.inspect_current_job(org, attempt, journal.get(org, attempt)['revision'])
    assert len(server.observed) == requests
    PostgresClusterCreateReceipts(start_gate).acknowledge(start_digest, job)
    current_row = journal.get(org, attempt)
    revision = current_row['revision']
    namespace_doc, *_, job_doc = build_sandbox_bundle(definition.profile, definition.attempt)
    bind_manifest(namespace_doc, definition)
    bind_manifest(job_doc, definition, namespace.uid)
    namespace_doc.update(status={'phase': 'Active'})
    namespace_doc['metadata'].update(uid=namespace.uid)
    job_doc['metadata'].update(uid=job.uid, resourceVersion='101')
    ns_path = f'/api/v1/namespaces/{namespace.name}'
    server.read_documents.update({
        ns_path: namespace_doc,
        f'/apis/batch/v1/namespaces/{namespace.name}/jobs/agent': job_doc,
        f'{ns_path}/pods': {'apiVersion': 'v1', 'kind': 'PodList', 'metadata': {}, 'items': []},
    })
    try:
        with pytest.raises(RunnerConflict, match='current attempt revision'):
            starter.inspect_current_job(org, attempt, revision - 1)
        other = connection.model_copy(update={'server': 'https://other-cluster.invalid'})
        elsewhere = PostgresClusterStarter(journal, other, lambda: pytest.fail('Credential request for wrong cluster'),
                                          lambda *_: True, trust)
        with pytest.raises(RunnerConflict, match='approved cluster'):
            elsewhere.inspect_current_job(org, attempt, revision)
        assert len(server.observed) == requests
        assert starter.inspect_current_job(org, attempt, revision) == Inspection('PENDING', 'OWNED_POD_NOT_OBSERVED')
        assert len(server.observed) == requests + 5
        requests = len(server.observed)
        revoked = PostgresClusterStarter(journal, connection, lambda: 'isolated-token',
                                        lambda *_: len(server.observed) == requests, trust)
        with pytest.raises(RunnerConflict, match='Current Job inspection policy denied'):
            revoked.inspect_current_job(org, attempt, revision)
        assert len(server.observed) == requests + 1
        assert server.mutations == [] and journal.get(org, attempt) == current_row
    finally:
        server.read_documents.clear()
    with journal.transaction(org) as cursor:
        now = journal.now(cursor)
    claim = WorkloadInputClaim(organization_id=org, installation_id=binding.installation_id,
        receiver_id=binding.receiver_id, attempt_id=attempt, plan_sha256=definition.fingerprint(),
        namespace_uid=namespace.uid, job_uid=job.uid, pod_name='agent-test', pod_uid='pod-uid', node_name='kata-node',
        peer_sha256='c' * 64, owner_epoch=epoch, recovery_epoch=binding.recovery_epoch,
        start_operation_sha256=hashlib.sha256(started['operation_token'].encode()).hexdigest(),
        issued_at=now, expires_at=started['lease_until'])
    resolve = workload_input_resolver(assembler, lambda *_: True)
    with pytest.raises(WorkloadInputDenied, match='OWNED_JOB_REQUIRED'):
        resolve(claim.model_copy(update={'job_uid': 'wrong-job'}))
    current, _, capsule = resolve(claim)
    body, inventory = receiver._read_completed(current, capsule)
    assert body == expected
    assert resolve(claim, inventory)[2] == delivery
    with journal.transaction(org) as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=FALSE')
    with pytest.raises(PermissionError):
        resolve(claim, inventory)
    assert journal.get(org, attempt)['state'] == 'Ready'
    engine = EngineStartObservation(workload=claim, consumed_input_sha256=definition.input_sha256,
        container_id='containerd://verified-agent', started_at=now, observed_at=now)
    proof = sign_engine_start(engine, monitor)
    policy = lambda *_: True
    with pytest.raises(PermissionError):
        starter.mark_running(proof, policy)
    with journal.transaction(org) as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=TRUE')
    with pytest.raises(WorkloadInputDenied, match='CLUSTER_OBSERVATION_FAILED'):
        starter.mark_running(proof, policy)
    assert journal.get(org, attempt)['state'] == 'Ready'
    with journal.transaction(org) as cursor:
        verified = verify_engine_start(proof, monitor.public_key(), now=journal.now(cursor))
        ready, _, _ = check_running_candidate(journal, cursor, verified, trust, policy, approved_cluster)
        # Exercise the journal commit independently of live Kubernetes acceptance.
        record_running(journal, cursor, ready, proof)
    recorded = journal.get(org, attempt)
    assert recorded['state'] == 'Running' and recorded['operation_state'] == 'IDLE'
    assert recorded['operation_token'] is None and recorded['reason'] == 'ENGINE_START_VERIFIED'
    with pytest.raises(WorkloadInputDenied, match='START_NOT_CURRENT'):
        resolve(claim, inventory)


def test_exact_base_is_opaque_payload_with_bound_parent_provenance(secured, journal):
    first = owned(journal)
    snapshot = publish(secured, first, b'AGENTS.md: untrusted artifact data')
    current = secured.read_current(*args(first))
    base = dict(current, snapshot_id=snapshot)
    candidate = plan(attempt='e' * 32).model_copy(update={'base_version': 1})
    expected = encode_input_payload(candidate, 'install-a', [], base)
    definition = candidate.model_copy(update={'input_sha256': hashlib.sha256(expected).hexdigest()})
    journal.create(definition, 'install-a', 'execution-e')
    consumer = journal.claim('org-a', 'e' * 32, 1, 30)
    bind(secured, consumer, parents=[snapshot])
    result = PostgresArtifactInputAssembler(secured).assemble(*args(consumer), sources=[])
    assert result == expected
    assert json.loads(result)['base']['snapshot_id'] == snapshot
    assert json.loads(result)['base']['trust_level'] == 'untrusted'

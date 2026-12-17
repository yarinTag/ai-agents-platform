"""Verify Runner startup and workload termination on the disposable Kata cluster."""
import base64
from contextlib import contextmanager, ExitStack
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import ssl
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID
from fastapi import FastAPI

from governance.sandbox_manifests import build_sandbox_bundle
from poc.tests.kata_private_services import private_https, private_monitor, revoke_certificate
from poc.tests.kata_workload_client import fetch_inside_guest
from poc.tests.kubernetes_https_support import authority_certificate
from poc.tests.runner_kata_acceptance import (
    CONTEXT, RUNTIME, kubectl, node, qemu_processes, require_disposable_cluster, wait_for, wait_for_job_pod,
)
from poc.tests.test_artifact_access import bind, secured
from poc.tests.test_artifact_postgres import args, artifacts
from poc.tests.test_runner_input_payload import SOURCE
from poc.tests.test_runner_monitor import certificate
from poc.tests.test_runner_postgres import journal, plan
from runner.cleanup_evidence import ReleaseObservation, TerminationObservation, sign_cleanup_observation
from runner.engine_start_evidence import EngineStartObservation, sign_engine_start
from runner.input_delivery_http import (
    RunnerInputDeliveryClient, input_delivery_router, ready_input_router, workload_input_router,
)
from runner.input_payload import canonical, encode_input_payload
from runner.input_receiver import InputCapsuleBlobs, RunnerInputReceiver
from runner.kubernetes_api import KubernetesCleanupApi
from runner.kubernetes_cleanup import CleanupResult, dispatch_cleanup, resource_path
from runner.kubernetes_inspect import Inspection
from runner.kubernetes_prerequisites import RuntimeClassExpectation, resource_quantities, scheduling_sha256
from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError
from runner.kubernetes_workload import KubernetesWorkloadObserver
from runner.models import OwnedResource, RunnerMachineProfiles
from runner.monitor_evidence import monitor_scope
from runner.monitor_http import MonitorChannelError
from runner.provisioning import PostgresClusterProvisioner
from runner.readiness import InstallationAcceptance, connection_sha256, receiver_key_sha256, sign_installation
from runner.releasing import PostgresClusterReleaser
from runner.starting import PostgresClusterStarter
from runner.workload_input_broker import RunnerWorkloadInputBroker
from runner.workload_input_identity import (
    WORKLOAD_INPUT_PATH, WORKLOAD_PROOF_HEADER, WorkloadInputClaim, encode_workload_proof, sign_workload,
)
from storage.artifact_input_assembly import PostgresArtifactInputAssembler
from storage.runner_cleanup_evidence import CleanupTrust
from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_input_dispatch import destination_resolver, locked_delivery, readiness_input_resolver
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_cleanup import PostgresRunnerCleanup
from storage.runner_postgres_effects import PostgresRunnerEffects
from storage.runner_postgres_operations import PostgresRunnerOperations
from storage.runner_ready import RunnerReadyTrust
from storage.runner_release import capsule_retirement_resolver
from storage.runner_workload_input import workload_input_resolver


def digest(value):
    return hashlib.sha256(value).hexdigest()


def create(document):
    return json.loads(kubectl('create', '-f', '-', '-o', 'json', document=document))


def controller_account(namespace):
    return 'kata-journal-' + namespace[-12:]


def release_account(namespace):
    return 'kata-release-' + namespace[-12:]


def temporary_credential(namespace):
    account = controller_account(namespace)
    create({'apiVersion': 'v1', 'kind': 'ServiceAccount',
            'metadata': {'name': account, 'namespace': 'default'}, 'automountServiceAccountToken': False})
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole', 'metadata': {'name': account},
            'rules': [
                {'apiGroups': [''], 'resources': ['namespaces'], 'verbs': ['create']},
                {'apiGroups': [''], 'resources': ['namespaces'], 'resourceNames': [namespace],
                 'verbs': ['get', 'delete']},
                {'apiGroups': ['node.k8s.io'], 'resources': ['runtimeclasses'], 'resourceNames': [RUNTIME],
                 'verbs': ['get']},
            ]})
    bind_role('ClusterRole', account)
    return kubectl('-n', 'default', 'create', 'token', account, '--duration=10m')


def read_only_release_credential(namespace):
    account = release_account(namespace)
    create({'apiVersion': 'v1', 'kind': 'ServiceAccount',
            'metadata': {'name': account, 'namespace': 'default'}, 'automountServiceAccountToken': False})
    resources = [('', 'namespaces', namespace), ('', 'serviceaccounts', 'sandbox'),
                 ('', 'resourcequotas', 'attempt'), ('networking.k8s.io', 'networkpolicies', 'deny-all'),
                 ('batch', 'jobs', 'agent')]
    rules = [{'apiGroups': [group], 'resources': [kind], 'resourceNames': [name], 'verbs': ['get']}
             for group, kind, name in resources]
    # The named disposable installation permits post-namespace reads through a
    # distinct observer credential. The mutation credential remains namespace-scoped.
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole',
            'metadata': {'name': account}, 'rules': rules})
    bind_role('ClusterRole', account)
    return kubectl('-n', 'default', 'create', 'token', account, '--duration=10m')


def bind_role(kind, name, namespace=None):
    metadata = {'name': name}
    if namespace is not None:
        metadata['namespace'] = namespace
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': f'{kind}Binding', 'metadata': metadata,
            'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': kind, 'name': name},
            'subjects': [{'kind': 'ServiceAccount', 'name': name, 'namespace': 'default'}]})


def authorize_namespace(namespace):
    account = controller_account(namespace)
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role',
            'metadata': {'name': account, 'namespace': namespace}, 'rules': [
                {'apiGroups': [''], 'resources': ['serviceaccounts', 'resourcequotas'], 'verbs': ['create', 'get']},
                {'apiGroups': [''], 'resources': ['serviceaccounts'], 'resourceNames': ['sandbox'],
                 'verbs': ['delete']},
                {'apiGroups': [''], 'resources': ['resourcequotas'], 'resourceNames': ['attempt'],
                 'verbs': ['delete']},
                {'apiGroups': ['networking.k8s.io'], 'resources': ['networkpolicies'],
                 'verbs': ['create', 'get', 'list']},
                {'apiGroups': ['networking.k8s.io'], 'resources': ['networkpolicies'],
                 'resourceNames': ['deny-all'], 'verbs': ['delete']},
                {'apiGroups': ['batch'], 'resources': ['jobs'], 'verbs': ['create', 'get']},
                {'apiGroups': ['batch'], 'resources': ['jobs'], 'resourceNames': ['agent'], 'verbs': ['delete']},
                {'apiGroups': [''], 'resources': ['pods'], 'verbs': ['get', 'list']},
            ]})
    bind_role('Role', account, namespace)


@contextmanager
def private_receiver(tmp_path, assembler, signer, attester, observe_workload, workload_policy, workload_peer):
    root = tmp_path / 'receiver'
    root.mkdir(mode=0o700)
    receiver = RunnerInputReceiver('receiver-a', InputCapsuleBlobs(root), os.urandom(64), signer,
        destination_resolver(assembler, lambda cursor, peer, row, binding: peer == 'kata-controller'))
    ready_resolver = readiness_input_resolver(
        assembler, lambda cursor, peer, row, binding: peer == 'kata-controller')
    app = FastAPI()
    app.include_router(input_delivery_router(receiver, lambda request: request.state.peer))
    app.include_router(ready_input_router(receiver, lambda request: request.state.peer, ready_resolver))
    broker = RunnerWorkloadInputBroker(receiver, attester.public_key(),
        workload_input_resolver(assembler, workload_policy), observe_workload)
    app.include_router(workload_input_router(broker, lambda request: request.state.peer))
    ca_key, ca = authority_certificate()
    ca_pem = ca.public_bytes(serialization.Encoding.PEM).decode()
    server_cert = certificate(tmp_path, ca_key, ca, 'kata-receiver', ExtendedKeyUsageOID.SERVER_AUTH)
    client_cert = certificate(tmp_path, ca_key, ca, 'kata-controller', ExtendedKeyUsageOID.CLIENT_AUTH)
    workload_cert = certificate(tmp_path, ca_key, ca, workload_peer, ExtendedKeyUsageOID.CLIENT_AUTH)

    with private_https(app, ca_pem, server_cert) as (connection, context):
        def revoke():
            return revoke_certificate(tmp_path, context, connection, ca_key, ca, workload_cert, client_cert)

        yield (RunnerInputDeliveryClient(connection, 'receiver-a', *client_cert, signer.public_key()),
               receiver, root, workload_cert, revoke)


def pod_sandboxes(namespace, pod):
    listed = node('crictl', 'pods', '--namespace', namespace, '--name', pod['metadata']['name'], '-o', 'json')
    return [item for item in (json.loads(listed).get('items') or []) if item['metadata']['uid'] == pod['metadata']['uid']]


def assert_owned_kata_vm(namespace, pod):
    sandbox, = pod_sandboxes(namespace, pod)
    assert sandbox['state'] == 'SANDBOX_READY'
    vm, = qemu_processes()
    assert f"sandbox-{sandbox['id']}" in node('cat', vm.removesuffix('/exe') + '/cmdline').split('\0')
    return sandbox, vm


def verify_live_machine_resources(definition, namespace, pod, vm):
    profile = definition.profile
    _, _, _, quota_manifest, job_manifest = build_sandbox_bundle(profile, definition.attempt)
    desired = job_manifest['spec']['template']['spec']['containers'][0]['resources']
    actual = pod['spec']['containers'][0]['resources']
    assert {key: resource_quantities(value) for key, value in actual.items()} == {
        key: resource_quantities(value) for key, value in desired.items()}
    quota_expected = resource_quantities(quota_manifest['spec']['hard'])

    def charged_quota():
        quota = json.loads(kubectl('-n', namespace, 'get', 'resourcequota', 'attempt', '-o', 'json'))
        return resource_quantities(quota['status'].get('used', {})) == quota_expected

    wait_for(charged_quota, 'The live Pod did not consume its exact configured quota.')

    container, = pod['status']['containerStatuses']
    container_id = container['containerID'].split('://', 1)[1]
    cri = json.loads(node('crictl', 'inspect', container_id))
    assert cri['status']['id'] == container_id and cri['status']['state'] == 'CONTAINER_RUNNING'
    limits = cri['info']['runtimeSpec']['linux']['resources']
    assert Fraction(limits['cpu']['quota'], limits['cpu']['period']) == Fraction(profile.cpu_millis, 1000), limits
    assert limits['memory']['limit'] == profile.memory_mib * 1024**2, limits

    # The physical QEMU process must be in the actual kubelet Pod cgroup.
    lines = node('cat', vm.removesuffix('/exe') + '/cgroup').splitlines()
    unified, = [line.removeprefix('0::') for line in lines if line.startswith('0::')]
    process_group = PurePosixPath(unified)
    assert process_group.is_absolute()
    pod_id = pod['metadata']['uid']
    pod_groups = [group for group in (process_group, *process_group.parents)
                  if group.name in {f'pod{pod_id}', f'kubepods-pod{pod_id.replace("-", "_")}.slice',
                                   f'kubepods-burstable-pod{pod_id.replace("-", "_")}.slice',
                                   f'kubepods-besteffort-pod{pod_id.replace("-", "_")}.slice'}]
    assert len(pod_groups) == 1, unified
    pod_group = PurePosixPath('/sys/fs/cgroup') / str(pod_groups[0]).lstrip('/')
    cpu_quota, period = map(int, node('cat', str(pod_group / 'cpu.max')).split())
    memory = int(node('cat', str(pod_group / 'memory.max')))
    assert Fraction(cpu_quota, period) == Fraction(profile.cpu_millis + profile.runtime_cpu_overhead_millis, 1000)
    assert memory == (profile.memory_mib + profile.runtime_memory_overhead_mib) * 1024**2
    print(f'Live Kata limits {profile.profile_id}: {profile.cpu_millis}m CPU, {profile.memory_mib}Mi memory; '
          f'kubelet Pod cgroup {cpu_quota}/{period} CPU and {memory} bytes.')


def assert_bootstrap_denied(proof, private_connection, workload_cert, journal):
    org = proof.claim.organization_id
    with journal.transaction(org) as cursor:
        assert journal.now(cursor) < proof.claim.expires_at
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_verify_locations(cadata=private_connection.ca_pem)
    tls.load_cert_chain(*workload_cert)
    with httpx.Client(verify=tls, trust_env=False, timeout=10) as client:
        response = client.post(private_connection.server + WORKLOAD_INPUT_PATH, content=b'',
            headers={WORKLOAD_PROOF_HEADER: encode_workload_proof(proof)})
    assert response.status_code == 403


def consume_and_start_engine(starter, definition, journal, owned_namespace, job, private_connection,
                             workload_cert, workload_peer, attester, monitor, workload_policy,
                             lifecycle, observations):
    org, attempt = definition.attempt.organization_id, definition.attempt.attempt_id
    namespace = owned_namespace.name
    pod = wait_for_job_pod(namespace, job.uid)
    pod_name = pod['metadata']['name']
    _, vm = assert_owned_kata_vm(namespace, pod)
    verify_live_machine_resources(definition, namespace, pod, vm)
    row = journal.get(org, attempt)
    with journal.transaction(org) as cursor:
        now = journal.now(cursor)
    claim = WorkloadInputClaim(
        organization_id=org, installation_id=row['installation_id'], receiver_id='receiver-a', attempt_id=attempt,
        plan_sha256=definition.fingerprint(), namespace_uid=owned_namespace.uid, job_uid=job.uid,
        pod_name=pod_name, pod_uid=pod['metadata']['uid'], node_name=pod['spec']['nodeName'],
        peer_sha256=digest(workload_peer.encode()), owner_epoch=row['owner_epoch'], recovery_epoch=row['recovery_epoch'],
        start_operation_sha256=digest(row['operation_token'].encode()), issued_at=now,
        expires_at=min(now + 90, row['lease_until'], row['deadline_at']))
    proof = sign_workload(claim, attester)
    fetch_inside_guest(CONTEXT, namespace, pod_name, definition, proof, private_connection, workload_cert)

    def engine_started():
        log = kubectl('-n', namespace, 'logs', pod_name, '-c', 'agent')
        return json.loads(log) if log else None

    observed = wait_for(engine_started, 'The fixture engine did not consume the input in the guest.')
    assert observed['input_sha256'] == definition.input_sha256
    assert observed['uid'] == definition.profile.uid
    assert observed['boot'] != node('cat', '/proc/sys/kernel/random/boot_id')
    assert observed['guest_cpus'] >= (definition.profile.cpu_millis + 999) // 1000
    assert observed['guest_memory_kib'] > 0
    print(f"Observed guest capacity: {observed['guest_cpus']} CPUs, {observed['guest_memory_kib']} KiB.")
    assert_owned_kata_vm(namespace, pod)
    pod = json.loads(kubectl('-n', namespace, 'get', 'pod', pod_name, '-o', 'json'))
    container, = pod['status']['containerStatuses']
    with journal.transaction(org) as cursor:
        now = journal.now(cursor)
        installation = journal.installation(cursor, org, row['installation_id'])
    engine_proof = sign_engine_start(EngineStartObservation(
        workload=claim, consumed_input_sha256=observed['input_sha256'], container_id=container['containerID'],
        started_at=observed['started_at'], observed_at=now), monitor)
    scope = monitor_scope('engine-start', row, installation, connection_sha256(starter.connection))
    observations[scope] = engine_proof
    assert lifecycle.observe_running(starter, *args(row), row['revision'], workload_policy) == (
        Inspection('RUNNING', 'ENGINE_START_VERIFIED'))
    running = journal.get(org, attempt)
    assert (running['state'], running['operation_state'], running['operation_token']) == ('Running', 'IDLE', None)

    # The same still-current proof and TLS identity must receive an explicit denial after settlement.
    assert_bootstrap_denied(proof, private_connection, workload_cert, journal)
    print('The Kata guest consumed the exact input through mTLS, settled signed Running and closed bootstrap access.')
    return proof


def cilium_endpoint(namespace, pod_name):
    endpoint = kubectl('-n', namespace, 'get', 'ciliumendpoint', pod_name, '--ignore-not-found', '-o', 'json')
    return json.loads(endpoint) if endpoint else None


def cilium_agent_endpoints(agent_pod):
    return json.loads(kubectl('-n', 'kube-system', 'exec', agent_pod, '-c', 'cilium-agent',
                             '--', 'cilium-dbg', 'endpoint', 'list', '-o', 'json'))


def verify_stop_and_cleanup(journal, api, definition, owned_namespace, job, current_policy,
                            monitor_key, lifecycle, observations, retire_broker):
    namespace = owned_namespace.name
    org, attempt = definition.attempt.organization_id, definition.attempt.attempt_id
    pod = wait_for_job_pod(namespace, job.uid)
    pod_uid, pod_name = pod['metadata']['uid'], pod['metadata']['name']
    sandbox, vm = assert_owned_kata_vm(namespace, pod)
    scratch = f'/var/lib/kubelet/pods/{pod_uid}/volumes/kubernetes.io~empty-dir/scratch'
    assert any(line.split()[4] == scratch and line.partition(' - ')[2].startswith('tmpfs ')
               for line in node('cat', '/proc/self/mountinfo').splitlines()), 'Owned scratch was not mounted as tmpfs.'
    endpoint = wait_for(lambda: cilium_endpoint(namespace, pod_name), 'Cilium did not publish a Pod endpoint.')
    assert any(owner['kind'] == 'Pod' and owner['uid'] == pod_uid
               for owner in endpoint['metadata']['ownerReferences'])
    agent, = json.loads(kubectl('-n', 'kube-system', 'get', 'pods', '-l', 'k8s-app=cilium',
        '--field-selector', f"spec.nodeName={pod['spec']['nodeName']}", '-o', 'json'))['items']
    agent_name = agent['metadata']['name']
    endpoint_id = endpoint['status']['id']
    assert any(item['id'] == endpoint_id for item in cilium_agent_endpoints(agent_name))

    cleanup = PostgresRunnerCleanup(journal, trust=CleanupTrust(api.connection_sha256, monitor_key.public_key()))
    row = journal.get(org, attempt)
    owned = {item['kind']: OwnedResource.model_validate(item) for item in json.loads(row['resources_json'])}
    guards = [owned[kind] for kind in ('NetworkPolicy', 'ResourceQuota', 'ServiceAccount', 'Namespace')]
    guard = owned['NetworkPolicy']

    def cleanup_policy(plan, operation, resource):
        targets = {'Stop': [job], 'Delete': guards}
        with journal.transaction(org) as cursor:
            return resource in targets.get(operation, ()) and current_policy(cursor, plan)

    guard_path = resource_path(namespace, guard)
    with pytest.raises(RunnerConflict, match='Effect not found'):
        dispatch_cleanup(cleanup, api, org, attempt, row['revision'], 'Delete', guard, authorize=cleanup_policy)
    assert api.get(guard_path)['metadata']['uid'] == guard.uid

    accepted = CleanupResult('REQUEST_ACCEPTED', 'DELETE_ACCEPTED_NOT_TERMINATION_PROOF')
    assert dispatch_cleanup(cleanup, api, org, attempt, row['revision'], 'Stop', job,
                            authorize=cleanup_policy) == accepted
    fenced = journal.get(org, attempt)
    assert (fenced['state'], fenced['revoked'], fenced['reason']) == ('Stopping', True, 'CLEANUP_REQUEST_ACCEPTED')
    broker_evidence = retire_broker()

    def workloads_gone():
        remaining_pods = json.loads(kubectl('-n', namespace, 'get', 'pods', '-o', 'json'))['items']
        return (api.get(resource_path(namespace, job)) is None and not remaining_pods
                and not qemu_processes()
                and not any(item['state'] == 'SANDBOX_READY' for item in pod_sandboxes(namespace, pod)))

    wait_for(workloads_gone, 'Job, Pods and Kata VM must be gone before signing termination.', timeout=80)
    assert api.get(guard_path)['metadata']['uid'] == guard.uid
    with pytest.raises(RunnerConflict, match='Effect not found'):
        dispatch_cleanup(cleanup, api, org, attempt, fenced['revision'], 'Delete', guard, authorize=cleanup_policy)
    with journal.transaction(org) as cursor:
        effect = PostgresRunnerEffects.effect(cursor, org, fenced['execution_id'],
                                              PostgresClusterCreateAuthority.effect_id(attempt, 'Job'))
        cursor.execute("SELECT cleanup_id,state,acknowledged_uid FROM sandbox_runner_cleanup "
                       "WHERE organization_id=%s AND attempt_id=%s AND operation='Stop'", (org, attempt))
        receipt = dict(cursor.fetchone())
        assert (receipt['state'], receipt['acknowledged_uid']) == ('REQUEST_ACCEPTED', job.uid)
        observed_at = journal.now(cursor)
        installation = journal.installation(cursor, org, fenced['installation_id'])
    proof = sign_cleanup_observation(TerminationObservation(
        organization_id=org, installation_id=api.installation_id, attempt_id=attempt,
        plan_sha256=fenced['plan_sha256'], cluster_connection_sha256=api.connection_sha256,
        recovery_epoch=fenced['recovery_epoch'], observed_at=observed_at,
        namespace_uid=owned_namespace.uid, job_uid=job.uid, job_request_sha256=effect['request_sha256'],
        execution_fence_sha256=digest(canonical({
            'revision': fenced['revision'], 'state': fenced['state'], 'revoked': fenced['revoked'], 'stop': receipt,
        })),
        all_workloads_terminated_sha256=digest(canonical({
            'job_uid': job.uid, 'pod_uid': pod['metadata']['uid'], 'sandbox_id': sandbox['id'],
            'qemu': vm, 'job_absent': True, 'namespace_pods_empty': True, 'vm_absent': True, 'sandbox_stopped': True,
        })),
    ), monitor_key)
    scope = monitor_scope('termination', fenced, installation, api.connection_sha256)
    observations[scope] = proof
    verified = lifecycle.observe_termination(cleanup, org, attempt, fenced['revision'], authorize=current_policy)
    assert (verified['state'], verified['reason']) == ('Stopping', 'TERMINATION_VERIFIED')
    wait_for(lambda: cilium_endpoint(namespace, pod_name) is None,
             'The Cilium endpoint outlived its owned Pod.', timeout=80)
    wait_for(lambda: all(item['id'] != endpoint_id for item in cilium_agent_endpoints(agent_name)),
             'Cilium agent retained the retired endpoint.', timeout=80)
    wait_for(lambda: not pod_sandboxes(namespace, pod),
             'The CRI sandbox was not removed after termination.', timeout=80)
    wait_for(lambda: not node('sh', '-c', 'if [ -e "$1" ]; then echo present; fi', 'check-scratch', scratch),
             'The kubelet did not remove the owned scratch volume.', timeout=80)
    for resource in guards:
        current = journal.get(org, attempt)
        result = dispatch_cleanup(cleanup, api, org, attempt, current['revision'], 'Delete', resource,
                                  authorize=cleanup_policy)
        assert result == accepted, (resource.kind, result)
        path = resource_path(namespace, resource)
        wait_for(lambda: api.get(path) is None, f'{resource.kind} remained after its UID-bound deletion.', timeout=80)

    current = journal.get(org, attempt)
    assert (current['state'], current['revoked']) == ('Stopping', True)
    with journal.transaction(org) as cursor:
        cursor.execute('SELECT operation,resource_kind,resource_uid,state,acknowledged_uid '
                       'FROM sandbox_runner_cleanup WHERE organization_id=%s AND attempt_id=%s', (org, attempt))
        receipts = {(item['operation'], item['resource_kind'], item['resource_uid'],
                     item['state'], item['acknowledged_uid']) for item in cursor.fetchall()}
    targets = [('Stop', job)] + [('Delete', resource) for resource in guards]
    assert receipts == {
        (operation, resource.kind, resource.uid, 'REQUEST_ACCEPTED', resource.uid)
        for operation, resource in targets
    }
    print('Kata workload and scratch retired, Cilium endpoint removed and all owned Kubernetes UIDs cleaned up.')
    return cleanup, {
        'runtime': {'termination': proof.model_dump(), 'scratch_path': scratch, 'scratch_absent': True,
                    'cri_sandbox_id': sandbox['id'], 'cri_sandbox_absent': True},
        'network': {'endpoint_uid': endpoint['metadata']['uid'], 'endpoint_id': endpoint_id,
                    'agent_uid': agent['metadata']['uid'], 'endpoint_absent': True, 'agent_endpoint_absent': True,
                    'guard_uid': guard.uid, 'guard_absent': True, 'namespace_uid': owned_namespace.uid},
        'broker': broker_evidence,
    }


def settle_release(journal, cleanup, observer, definition, current_policy, lifecycle, observations,
                   monitor_key, evidence, retired):
    org, attempt = definition.attempt.organization_id, definition.attempt.attempt_id
    row = journal.get(org, attempt)
    namespace = build_sandbox_bundle(definition.profile, definition.attempt)[0]['metadata']['name']
    resources = tuple(OwnedResource.model_validate(item) for item in json.loads(row['resources_json']))
    assert all(observer.get(resource_path(namespace, item)) is None for item in resources)
    releaser = PostgresClusterReleaser(cleanup, observer, current_policy)
    revision = row['revision']
    receipts = releaser.receipts_sha256(org, attempt, revision)
    with journal.transaction(org) as cursor:
        now = journal.now(cursor)
        installation = journal.installation(cursor, org, row['installation_id'])
    proof = sign_cleanup_observation(ReleaseObservation(
        organization_id=org, installation_id=row['installation_id'], attempt_id=attempt,
        plan_sha256=definition.fingerprint(), cluster_connection_sha256=observer.connection_sha256,
        recovery_epoch=row['recovery_epoch'], observed_at=now, attempt_revision=revision, receipts_sha256=receipts,
        runtime_and_storage_removed_sha256=digest(canonical({
            'runtime': evidence['runtime'], 'retirement': retired.model_dump(),
        })),
        network_removed_sha256=digest(canonical(evidence['network'])),
        broker_credentials_revoked_sha256=digest(canonical(evidence['broker'])),
    ), monitor_key)
    scope = monitor_scope('release', row, installation, observer.connection_sha256, receipts_sha256=receipts)
    with pytest.raises(MonitorChannelError, match='MONITOR_OBSERVATION_UNAVAILABLE'):
        lifecycle.observe_release(releaser, org, attempt, revision)
    assert journal.get(org, attempt) == row
    observations[scope] = proof
    released = lifecycle.observe_release(releaser, org, attempt, revision)
    assert (released['state'], released['reason'], released['revoked']) == ('Released', 'RELEASE_VERIFIED', True)
    assert (released['operation_state'], released['operation_token'], released['claim_token'], released['lease_until']) == (
        'IDLE', None, None, 0)
    with journal.transaction(org) as cursor:
        effect = PostgresRunnerEffects.effect(cursor, org, row['execution_id'], 'runner-release:' + attempt)
        assert effect['state'] == 'SUCCEEDED'
        assert json.loads(effect['receipt_json']) == proof.model_dump()
    with pytest.raises(RunnerConflict):
        lifecycle.observe_release(releaser, org, attempt, released['revision'])
    journal.rotate_recovery_epoch(org, row['installation_id'])
    assert journal.get(org, attempt) == released
    print('Runner Released settled from the independent signed monitor and live absence of every owned UID.')


@pytest.mark.parametrize('machine_size', ['Standard', 'Large', 'X-Large'])
def test_signed_ready_start_stop_and_cleanup_on_the_kata_cluster(secured, journal, tmp_path, machine_size):
    evidence_path = os.environ.get('RUNNER_KATA_GUEST_EVIDENCE')
    if not evidence_path:
        if os.environ.get('RUNNER_KATA_DISPOSABLE_CLUSTER') == 'ai56-kata':
            pytest.fail('The Kata guest and network evidence is required in this job.')
        pytest.skip('Requires the disposable Kata and Cilium CI cluster.')
    require_disposable_cluster()
    guest_evidence = Path(evidence_path).read_bytes()
    assert b'owned Pod and QEMU process were removed' in guest_evidence
    assert b'DNS IPv4: timeout' in guest_evidence and b'DNS IPv6: timeout' in guest_evidence
    other = plan(attempt=uuid4().hex)
    image = os.environ['RUNNER_KATA_WORKLOAD_IMAGE']
    assert image.startswith('localhost:5001/kata-workload@sha256:')
    profiles = RunnerMachineProfiles.model_validate({
        label: {**other.profile.model_dump(), 'profile_id': f'kata-{label.lower()}',
                'runtime_class': RUNTIME, 'image': image, 'cpu_millis': cpu, 'memory_mib': memory}
        for label, cpu, memory in (
            ('Standard', 500, 512), ('Large', 1000, 1024), ('X-Large', 2000, 2048),
        )
    })
    profile = profiles.for_size(machine_size)
    print(f'Validating full Kata lifecycle for {machine_size}.')
    candidate = other.model_copy(update={
        'profile': profile, 'attempt': other.attempt.model_copy(update={'profile_sha256': profile.fingerprint()}),
    })
    org, attempt = candidate.attempt.organization_id, candidate.attempt.attempt_id
    sources = [{'source': SOURCE, 'content': b'isolated signed Kata acceptance input'}]
    payload = encode_input_payload(candidate, 'install-a', sources, None)
    definition = candidate.model_copy(update={'input_sha256': digest(payload)})
    node_class = json.loads(kubectl('get', 'runtimeclass', RUNTIME, '-o', 'json'))
    runtime = RuntimeClassExpectation(uid=node_class['metadata']['uid'], handler=RUNTIME,
                                      scheduling_sha256=scheduling_sha256(node_class['scheduling']))
    config = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))['clusters'][0]['cluster']
    connection = ClusterConnection(server=config['server'],
                                   ca_pem=base64.b64decode(config['certificate-authority-data'], validate=True).decode())
    namespace = build_sandbox_bundle(profile, definition.attempt)[0]['metadata']['name']
    admission = Path(__file__).resolve().parents[1] / 'governance' / 'sandbox-network-admission.yaml'
    kubectl('apply', '-f', str(admission))
    credential = temporary_credential(namespace)
    observer_credential = read_only_release_credential(namespace)
    journal.register_installation(org, 'install-a')
    row = journal.create(definition, 'install-a', 'kata-journal-ci')
    owner = journal.claim(org, attempt, row['revision'], 240)
    with journal.transaction(org) as cursor:
        cursor.execute('INSERT INTO test_source_authority VALUES (%s,%s,TRUE)', ('user-a', SOURCE['resource_id']))
    bind(secured, owner, sources=[SOURCE])
    operations = PostgresRunnerOperations(journal)
    operation = operations.begin(*args(owner), owner['revision'], 'Provision')

    def policy(cursor, current):
        cursor.execute('SELECT allowed FROM test_source_authority WHERE actor=%s AND resource_id=%s FOR SHARE',
                       (current.initiator_id, SOURCE['resource_id']))
        permission = cursor.fetchone()
        return current == definition and permission is not None and permission['allowed'] is True

    workload_peer = f'kata-workload-{attempt}'

    def workload_policy(cursor, row, current, claim):
        return claim.peer_sha256 == digest(workload_peer.encode()) and policy(cursor, current)

    gate = PostgresClusterCreateAuthority(journal, definition, owner['claim_token'], owner['owner_epoch'],
                                         operation['operation_token'], policy)
    provisioner = PostgresClusterProvisioner(gate, connection, lambda: credential)
    assembler = PostgresArtifactInputAssembler(secured)
    cleanup_verified = False
    receiver_stack = ExitStack()
    try:
        owned_namespace = provisioner.provision_next()
        assert owned_namespace.kind == 'Namespace' and owned_namespace.name == namespace
        authorize_namespace(namespace)
        for kind in provisioner.KINDS[1:]:
            assert provisioner.provision_next().kind == kind
        assert provisioner.provision_next() is None
        assert journal.get(org, attempt)['state'] == 'Preparing'
        extra = build_sandbox_bundle(profile, definition.attempt)[2]
        extra['metadata']['name'] = 'must-be-denied'

        def admission_rejection():
            try:
                kubectl('create', '--dry-run=server', '-f', '-', document=extra)
            except RuntimeError as error:
                assert 'Runner namespaces require the single deny-all' in str(error), str(error)
                return str(error).encode()
            return None

        fencing_evidence = wait_for(admission_rejection, 'The Runner policy admission check did not take effect.')

        def prerequisites_observed():
            try:
                return provisioner.verify_prerequisites(profiles, machine_size, runtime)
            except ClusterTransportError as error:
                if error.code != 'QUOTA_NOT_OBSERVED':
                    raise
                return None

        wait_for(prerequisites_observed, 'Kubernetes did not report the provisioned quota.')
        different_size = next(size for size in ('Standard', 'Large', 'X-Large') if size != machine_size)
        with pytest.raises(RunnerConflict, match='Machine profile'):
            provisioner.verify_prerequisites(profiles, different_size, runtime)
        sender = Ed25519PrivateKey.generate()
        installer = Ed25519PrivateKey.generate()
        attester = Ed25519PrivateKey.generate()
        monitor = Ed25519PrivateKey.generate()
        cleanup_monitor = Ed25519PrivateKey.generate()
        observations = {}
        lifecycle = receiver_stack.enter_context(private_monitor(tmp_path / 'monitor', observations))
        trust = RunnerReadyTrust(installer.public_key(), sender.public_key(), assembler)
        receiver_session = private_receiver(tmp_path, assembler, sender, attester,
            KubernetesWorkloadObserver(connection, lambda: credential), workload_policy, workload_peer)
        client, receiver, blob_root, workload_cert, revoke_workload_cert = receiver_stack.enter_context(receiver_session)
        with provisioner.prepare_input(assembler, tmp_path, sources=sources) as prepared:
            delivery = provisioner.deliver_input(assembler, prepared, client)
            assert journal.get(org, attempt)['state'] == 'Preparing'
            with journal.transaction(org) as cursor:
                now = journal.now(cursor)
            approval = sign_installation(InstallationAcceptance(
                organization_id=org, installation_id='install-a', profile_sha256=profile.fingerprint(),
                cluster_connection_sha256=connection_sha256(connection),
                receiver_connection_sha256=connection_sha256(client.connection), receiver_id='receiver-a',
                receiver_key_sha256=receiver_key_sha256(trust.receiver_key), runtime_class=runtime,
                vm_isolation_sha256=digest(guest_evidence),
                admission_fencing_sha256=digest(fencing_evidence),
                network_enforcement_sha256=digest(guest_evidence),
                bootstrap_input_sha256=digest(canonical(delivery.model_dump())),
                accepted_at=now - 1, expires_at=now + 90, observation_max_age_seconds=60,
            ), installer)
            assert provisioner.mark_ready(prepared, client, profiles, machine_size, approval, trust) == (
                Inspection('READY', 'PREPARATION_VERIFIED'))
        row = journal.get(org, attempt)
        assert row['state'] == 'Ready' and row['operation_state'] == 'IDLE'
        assert not qemu_processes(), 'The isolated Kata node already has a QEMU process.'
        starter = PostgresClusterStarter(journal, connection, lambda: credential, policy, trust,
                                        monitor_key=monitor.public_key())
        job = starter.start(*args(owner), row['revision'])
        persisted = journal.get(org, attempt)
        assert (persisted['state'], persisted['operation'], persisted['operation_state']) == ('Ready', 'Start', 'STARTED')
        assert OwnedResource.model_validate(json.loads(persisted['resources_json'])[-1]) == job
        live = json.loads(kubectl('-n', namespace, 'get', 'job', job.name, '-o', 'json'))
        assert live['metadata']['uid'] == job.uid and live['spec']['template']['spec']['runtimeClassName'] == RUNTIME
        print('Signed Ready and acknowledged Start settled against PostgreSQL and the real Kata cluster API.')
        workload_proof = consume_and_start_engine(starter, definition, journal, owned_namespace, job, client.connection,
            workload_cert, workload_peer, attester, monitor, workload_policy, lifecycle, observations)

        def retire_broker():
            assert_bootstrap_denied(workload_proof, client.connection, workload_cert, journal)
            revocation = revoke_workload_cert()
            return {**revocation, 'workload_proof_sha256': digest(canonical(workload_proof.model_dump())),
                    'revoked_attempt_http_status': 403}
        ca_file = tmp_path / 'kube-ca.pem'
        ca_file.write_bytes(connection.ca_pem.encode('ascii'))
        cleanup_api = KubernetesCleanupApi(server=connection.server, ca_file=ca_file, installation_id='install-a',
                                           token_provider=lambda: credential)
        try:
            cleanup, evidence = verify_stop_and_cleanup(journal, cleanup_api, definition, owned_namespace, job,
                policy, cleanup_monitor, lifecycle, observations, retire_broker)
            cleanup_verified = True
        finally:
            cleanup_api.close()
        stored, = blob_root.rglob(delivery.capsule_sha256)
        resolve = capsule_retirement_resolver(
            journal, cleanup.trust, lambda cursor, peer, plan: peer == 'kata-cleanup' and policy(cursor, plan))
        revision = journal.get(org, attempt)['revision']
        with pytest.raises(RunnerConflict, match='Current release policy denied'):
            receiver.retire('kata-controller', org, attempt, revision, resolve=resolve)
        assert stored.is_file()
        with pytest.raises(RunnerConflict, match='current revoked attempt revision'):
            receiver.retire('kata-cleanup', org, attempt, revision - 1, resolve=resolve)
        assert stored.is_file()
        retired = receiver.retire('kata-cleanup', org, attempt, revision, resolve=resolve)
        with journal.transaction(org) as cursor:
            current, _ = journal.locked_attempt(cursor, org, attempt)
            settled_delivery = locked_delivery(cursor, current, definition)
        assert settled_delivery.readback == delivery
        retired.verify(sender.public_key(), settled_delivery, revision, now=retired.retired_at)
        assert not stored.exists()
        print('The exact encrypted Runner input capsule was durably retired after verified cleanup.')
        observer = KubernetesCleanupApi(server=connection.server, ca_file=ca_file, installation_id='install-a',
                                        token_provider=lambda: observer_credential)
        try:
            settle_release(journal, cleanup, observer, definition, policy, lifecycle, observations,
                           cleanup_monitor, evidence, retired)
            print(f'{machine_size} completed the full Kata Runner lifecycle.')
        finally:
            observer.close()
    finally:
        receiver_stack.close()
        if not cleanup_verified:
            kubectl('delete', 'namespace', namespace, '--ignore-not-found', '--wait=true', '--timeout=60s', timeout=70)
        accounts = (controller_account(namespace), release_account(namespace))
        kubectl('delete', 'serviceaccounts', *accounts, '-n', 'default', '--ignore-not-found')
        kubectl('delete', 'clusterrolebindings', *accounts, '--ignore-not-found')
        kubectl('delete', 'clusterroles', *accounts, '--ignore-not-found')

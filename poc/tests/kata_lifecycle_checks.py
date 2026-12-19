"""Observe the live Kata workload and settle its signed lifecycle evidence."""
from fractions import Fraction
import hashlib
import json
from pathlib import PurePosixPath
import ssl

import httpx
import pytest

from governance.sandbox_manifests import build_sandbox_bundle
from poc.tests.kata_workload_client import fetch_inside_guest
from poc.tests.runner_kata_acceptance import CONTEXT, kubectl, node, qemu_processes, wait_for, wait_for_job_pod
from poc.tests.test_artifact_postgres import args
from runner.cleanup_evidence import ReleaseObservation, TerminationObservation, sign_cleanup_observation
from runner.engine_start_evidence import EngineStartObservation, sign_engine_start
from runner.input_payload import canonical
from runner.kubernetes_cleanup import CleanupResult, dispatch_cleanup, resource_path
from runner.kubernetes_inspect import Inspection
from runner.kubernetes_prerequisites import resource_quantities
from runner.models import OwnedResource
from runner.monitor_evidence import monitor_scope
from runner.monitor_http import MonitorChannelError
from runner.readiness import connection_sha256
from runner.releasing import PostgresClusterReleaser
from runner.workload_input_identity import (
    WORKLOAD_INPUT_PATH, WORKLOAD_PROOF_HEADER, WorkloadInputClaim, encode_workload_proof, sign_workload,
)
from storage.runner_cleanup_evidence import CleanupTrust
from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_cleanup import PostgresRunnerCleanup
from storage.runner_postgres_effects import PostgresRunnerEffects


def digest(value):
    return hashlib.sha256(value).hexdigest()


def verify_interrupted_observation(journal, org, attempt, expected, interrupt, observe):
    interrupt.set()
    try:
        with pytest.raises(MonitorChannelError, match='MONITOR_OBSERVATION_UNVERIFIED'):
            observe()
        assert journal.get(org, attempt) == expected
    finally:
        interrupt.clear()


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
                             lifecycle, observations, interrupt):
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
    verify_interrupted_observation(journal, org, attempt, row, interrupt,
        lambda: lifecycle.observe_running(starter, *args(row), row['revision'], workload_policy))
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
                            monitor_key, lifecycle, observations, retire_broker, interrupt):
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
    verify_interrupted_observation(journal, org, attempt, fenced, interrupt,
        lambda: lifecycle.observe_termination(cleanup, org, attempt, fenced['revision'], authorize=current_policy))
    assert api.get(guard_path)['metadata']['uid'] == guard.uid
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
                   monitor_key, evidence, retired, interrupt):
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
    verify_interrupted_observation(journal, org, attempt, row, interrupt,
        lambda: lifecycle.observe_release(releaser, org, attempt, revision))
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

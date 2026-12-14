"""Recorded and disposable Kubernetes cases for installed guard observations."""
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
import time
from uuid import uuid4

import pytest

from governance.sandbox_manifests import build_sandbox_bundle
from poc.tests.runner_kubernetes_support import (
    cluster, create, delete, install_admission_policy, verify_pod_deadline_admission, verify_profile_admission,
    verify_runtimeclass_protection,
)
from poc.tests.test_runner_journal import make_plan
from runner.kubernetes_inspect import Inspection, inspect_job
from runner.kubernetes_prerequisites import RuntimeClassExpectation, inspect_prerequisites, scheduling_sha256
from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError, bind_manifest
from runner.kubernetes_transport import KubernetesTransport
from runner.kubernetes_workload import matches_workload_spec
from runner.models import OwnedResource, RunnerMachineProfiles, RunnerPlan


class RecordedCluster:
    """Restores distinct Kubernetes documents for pure policy tests."""

    def __init__(self, plan):
        namespace, account, policy, quota, _ = build_sandbox_bundle(plan.profile, plan.attempt)
        self.owned = tuple(OwnedResource(kind=entry['kind'], name=entry['metadata']['name'], uid=uid)
                           for uid, entry in zip(('ns-uid', 'sa-uid', 'net-uid', 'quota-uid'),
                                                (namespace, account, policy, quota), strict=True))
        for resource, manifest in zip(self.owned, (namespace, account, policy, quota), strict=True):
            bind_manifest(manifest, plan, None if resource.kind == 'Namespace' else self.owned[0].uid)
            manifest['metadata'].update(uid=resource.uid, resourceVersion='100')
        namespace['status'] = {'phase': 'Active'}
        namespace['metadata']['labels']['kubernetes.io/metadata.name'] = self.owned[0].name
        policy['spec'].pop('egress')  # Kubernetes may omit empty rule arrays.
        policy['spec'].pop('ingress')
        policy['spec']['policyTypes'].reverse()
        quota['status'] = {'hard': dict(quota['spec']['hard']), 'used': dict.fromkeys(quota['spec']['hard'], '0')}
        quota['status']['hard']['requests.cpu'] = '0.6'
        quota['status']['hard']['requests.memory'] = '603979776'
        self.runtime = {'apiVersion': 'node.k8s.io/v1', 'kind': 'RuntimeClass',
                        'metadata': {'name': plan.profile.runtime_class, 'uid': 'runtime-uid', 'resourceVersion': '112'},
                        'handler': 'kata', 'overhead': {'podFixed': {'cpu': '0.1', 'memory': '65536Ki'}},
                        'scheduling': {'nodeSelector': {'example.com.node-restriction.kubernetes.io/worker': 'vm'}}}
        self.approved = RuntimeClassExpectation(uid='runtime-uid', handler='kata',
                                                scheduling_sha256=scheduling_sha256(self.runtime['scheduling']))
        self.policy_list = {'kind': 'NetworkPolicyList', 'apiVersion': 'networking.k8s.io/v1',
                            'metadata': {'resourceVersion': '101'}, 'items': [deepcopy(policy)]}
        ns = f'/api/v1/namespaces/{self.owned[0].name}'
        self.ns_path = ns
        self.job_path = f'/apis/batch/v1/namespaces/{self.owned[0].name}/jobs/agent'
        self.docs = {ns: namespace, f'{ns}/serviceaccounts/sandbox': account,
                     f'/apis/networking.k8s.io/v1/namespaces/{self.owned[0].name}/networkpolicies/deny-all': policy,
                     f'{ns}/resourcequotas/attempt': quota, self.job_path: None}

    def get(self, path):
        return deepcopy(self.docs[path])

    def runtime_class(self):
        return deepcopy(self.runtime)

    def network_policies(self):
        return deepcopy(self.policy_list)


def test_prerequisites_match_bounded_canonical_kubernetes_quantities():
    plan = make_plan()
    cluster = RecordedCluster(plan)
    inspect_prerequisites(cluster, plan, cluster.owned, cluster.approved)


@pytest.mark.parametrize(('conditions', 'expected'), [
    ([{'type': 'Complete', 'status': 'True'}], Inspection('TERMINAL', 'JOB_COMPLETE_NOT_CLEANUP_PROOF')),
    ([{'type': 'Failed', 'status': 'True', 'reason': 'DeadlineExceeded'}],
     Inspection('TERMINAL', 'JOB_DEADLINE_EXCEEDED')),
    ([{'type': 'FailureTarget', 'status': 'True'}], Inspection('PRESENT', 'JOB_TERMINATION_PENDING')),
    ([{'type': 'Failed', 'status': 'True'}, {'type': 'Complete', 'status': 'True'}],
     Inspection('UNKNOWN', 'CONTRADICTORY_JOB_CONDITIONS')),
])
def test_job_conditions_report_diagnostics_without_lifecycle_settlement(conditions, expected):
    plan = make_plan()
    reader = RecordedCluster(plan)
    job = bind_manifest(build_sandbox_bundle(plan.profile, plan.attempt)[-1], plan, reader.owned[0].uid)
    job['metadata'].update(uid='job-uid', resourceVersion='102')
    job['status'] = {'conditions': conditions}
    reader.docs[reader.job_path] = job
    receipt = OwnedResource(kind='Job', name='agent', uid='job-uid')
    assert inspect_job(reader, plan, (*reader.owned, receipt)) == expected


def test_pod_list_type_metadata_is_inherited_and_owner_uid_is_required():
    plan = make_plan()
    reader = RecordedCluster(plan)
    namespace = reader.owned[0]
    job = bind_manifest(build_sandbox_bundle(plan.profile, plan.attempt)[-1], plan, namespace.uid)
    job['metadata'].update(uid='job-uid', resourceVersion='102')
    reader.docs[reader.job_path] = job
    receipt = OwnedResource(kind='Job', name='agent', uid='job-uid')
    template = job['spec']['template']
    pod = {**deepcopy(template), 'status': {
        'phase': 'Pending',
        'conditions': [{'type': 'PodScheduled', 'status': 'False', 'reason': 'Unschedulable'}],
    }}
    owner = {'apiVersion': 'batch/v1', 'kind': 'Job', 'name': 'agent', 'uid': receipt.uid, 'controller': True}
    pod['metadata'].update(uid='pod-uid', namespace=namespace.name, ownerReferences=[owner])
    reader.job_pods = lambda _: {'apiVersion': 'v1', 'kind': 'PodList', 'metadata': {}, 'items': [pod]}
    owned = (*reader.owned, receipt)
    assert inspect_job(reader, plan, owned) == Inspection('PENDING', 'POD_UNSCHEDULABLE')
    owner['uid'] = 'foreign-job-uid'
    assert inspect_job(reader, plan, owned) == Inspection('UNKNOWN', 'POD_IDENTITY_MISMATCH')


@pytest.mark.parametrize(('change', 'reason'), [
    ('namespace-replaced', 'PREREQUISITE_UID_CHANGED'),
    ('namespace-terminating', 'NAMESPACE_NOT_ACTIVE'),
    ('plan-annotation', 'CREATE_METADATA_MISMATCH'),
    ('runtime-handler', 'RUNTIME_CLASS_MISMATCH'),
    ('runtime-scheduling', 'RUNTIME_CLASS_MISMATCH'),
    ('runtime-overhead', 'RUNTIME_CLASS_OVERHEAD_MISMATCH'),
    ('service-account-token', 'SERVICE_ACCOUNT_NOT_TOKEN_FREE'),
    ('extra-policy', 'NETWORK_POLICY_INVENTORY_MISMATCH'),
    ('continued-list', 'NETWORK_POLICY_INVENTORY_MISMATCH'),
    ('quota-in-use', 'QUOTA_NOT_OBSERVED'),
    ('quota-limit-drift', 'QUOTA_NOT_OBSERVED'),
    ('unexpected-job', 'UNEXPECTED_AGENT_JOB'),
])
def test_drift_and_incomplete_guards_stop_observation(change, reason):
    plan = make_plan()
    cluster = RecordedCluster(plan)
    namespace = cluster.docs[cluster.ns_path]
    account = cluster.docs[cluster.ns_path + '/serviceaccounts/sandbox']
    quota = cluster.docs[cluster.ns_path + '/resourcequotas/attempt']
    if change == 'namespace-replaced':
        namespace['metadata']['uid'] = 'other-uid'
    if change == 'namespace-terminating':
        namespace['status']['phase'] = 'Terminating'
    if change == 'plan-annotation':
        account['metadata']['annotations']['platform.ai/plan-sha256'] = 'drifted'
    if change == 'runtime-handler':
        cluster.runtime['handler'] = 'runc'
    if change == 'runtime-scheduling':
        cluster.runtime['scheduling']['tolerations'] = [{'operator': 'Exists'}]
    if change == 'runtime-overhead':
        cluster.runtime['overhead']['podFixed']['memory'] = '64M'
    if change == 'service-account-token':
        account['secrets'] = [{'name': 'unexpected-secret'}]
    if change == 'extra-policy':
        cluster.policy_list['items'].append(deepcopy(cluster.policy_list['items'][0]))
    if change == 'continued-list':
        cluster.policy_list['metadata']['continue'] = 'another-page'
    if change == 'quota-in-use':
        quota['status']['used']['pods'] = '1'
    if change == 'quota-limit-drift':
        quota['status']['hard']['limits.cpu'] = '599m'
    if change == 'unexpected-job':
        cluster.docs[cluster.job_path] = {'kind': 'Job'}
    with pytest.raises(ClusterTransportError, match=reason) as error:
        inspect_prerequisites(cluster, plan, cluster.owned, cluster.approved)
    assert error.value.outcome == 'READ_FAILED'
    assert error.value.resource is None


def test_acknowledgements_cannot_be_swapped_or_supplied_by_resource_name():
    plan = make_plan()
    cluster = RecordedCluster(plan)
    with pytest.raises(ClusterTransportError, match='PREREQUISITE_RECEIPTS_REQUIRED'):
        inspect_prerequisites(cluster, plan, cluster.owned[1:], cluster.approved)
    with pytest.raises(ClusterTransportError, match='PREREQUISITE_RECEIPT_OUTSIDE_PLAN'):
        other = cluster.owned[1].model_copy(update={'name': 'another-account'})
        inspect_prerequisites(cluster, plan, (cluster.owned[0], other, *cluster.owned[2:]), cluster.approved)


def test_namespace_change_during_observation_is_detected():
    plan = make_plan()
    cluster = RecordedCluster(plan)

    def runtime_class():
        cluster.docs[cluster.ns_path]['metadata']['resourceVersion'] = '102'
        return deepcopy(cluster.runtime)

    cluster.runtime_class = runtime_class
    with pytest.raises(ClusterTransportError, match='CLUSTER_PREREQUISITES_CHANGED'):
        inspect_prerequisites(cluster, plan, cluster.owned, cluster.approved)


def test_machine_labels_resolve_only_explicit_operator_profiles():
    plan = make_plan()
    baseline = plan.profile.model_dump()
    sizes = RunnerMachineProfiles.model_validate({
        'Standard': baseline,
        'Large': {**baseline, 'cpu_millis': 1000, 'profile_id': 'test-large'},
        'X-Large': {**baseline, 'cpu_millis': 2000, 'profile_id': 'test-x-large'},
    })
    assert sizes.for_size('Standard').fingerprint() == plan.attempt.profile_sha256
    assert sizes.for_size('Large').cpu_millis == 1000
    assert sizes.for_size('X-Large').cpu_millis == 2000
    with pytest.raises(ValueError, match='Unknown Runner machine size'):
        sizes.for_size('x-large')


def _reader_token(admin, namespace, runtime_class, cleanup):
    account = 'prerequisite-reader'
    ns_path = f'/api/v1/namespaces/{namespace}'
    create(admin, f'{ns_path}/serviceaccounts', {
        'apiVersion': 'v1', 'kind': 'ServiceAccount', 'metadata': {'name': account},
        'automountServiceAccountToken': False,
    })
    rbac_version = 'rbac.authorization.k8s.io/v1'
    subject = {'kind': 'ServiceAccount', 'name': account, 'namespace': namespace}
    for prefix, kind, name, rules in (
        (f'/apis/{rbac_version}', 'ClusterRole', runtime_class, [
            {'apiGroups': [''], 'resources': ['namespaces'], 'resourceNames': [namespace], 'verbs': ['get']},
            {'apiGroups': ['node.k8s.io'], 'resources': ['runtimeclasses'],
             'resourceNames': [runtime_class], 'verbs': ['get']},
        ]),
        (f'/apis/{rbac_version}/namespaces/{namespace}', 'Role', account, [
            {'apiGroups': [''], 'resources': ['serviceaccounts'], 'resourceNames': ['sandbox'], 'verbs': ['get']},
            {'apiGroups': [''], 'resources': ['resourcequotas'], 'resourceNames': ['attempt'], 'verbs': ['get']},
            {'apiGroups': ['networking.k8s.io'], 'resources': ['networkpolicies'], 'verbs': ['get', 'list']},
            {'apiGroups': ['batch'], 'resources': ['jobs'], 'resourceNames': ['agent'], 'verbs': ['get']},
            {'apiGroups': [''], 'resources': ['pods'], 'verbs': ['list']},
        ]),
    ):
        for resource in (
            {'kind': kind, 'rules': rules},
            {'kind': f'{kind}Binding', 'subjects': [subject],
             'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': kind, 'name': name}},
        ):
            collection = f"{prefix}/{resource['kind'].lower()}s"
            result = create(admin, collection, {**resource, 'apiVersion': rbac_version, 'metadata': {'name': name}})
            if kind == 'ClusterRole':
                cleanup.callback(delete, admin, f'{collection}/{name}', result['metadata']['uid'])
    credential = create(admin, f'{ns_path}/serviceaccounts/{account}/token', {
        'apiVersion': 'authentication.k8s.io/v1', 'kind': 'TokenRequest', 'spec': {'expirationSeconds': 600},
    })
    return credential['status']['token']


def _verify_admitted_workload(admin, ns_path, job):
    template = job['spec']['template']
    expected = template['spec']
    jobs_path = f"/apis/batch/v1/namespaces/{job['metadata']['namespace']}/jobs?dryRun=All"
    admitted_job = create(admin, jobs_path, job)
    assert matches_workload_spec(admitted_job['spec']['template']['spec'], expected)
    pod = {'apiVersion': 'v1', 'kind': 'Pod',
           'metadata': {**template['metadata'], 'name': 'admission-check'}, 'spec': deepcopy(expected)}
    pods_path = f'{ns_path}/pods?dryRun=All'
    admitted_pod = create(admin, pods_path, pod)
    assert matches_workload_spec(admitted_pod['spec'], expected)
    pod['spec']['containers'][0]['env'].append({'name': 'RUNNER_CONTRACT_FIXTURE', 'value': 'unapproved'})
    changed = create(admin, pods_path, pod)
    assert not matches_workload_spec(changed['spec'], expected)


@pytest.mark.parametrize('machine_size', ['Standard', 'Large', 'X-Large'])
def test_disposable_cluster_prerequisites_and_policy_drift(cluster, machine_size):
    baseline = make_plan().model_dump()
    attempt_id = uuid4().hex
    runtime_name = f'prerequisites-{attempt_id}'
    sizes = RunnerMachineProfiles.model_validate({
        label: {**baseline['profile'], 'profile_id': profile_id, 'runtime_class': runtime_name,
                'cpu_millis': cpu, 'memory_mib': memory}
        for label, profile_id, cpu, memory in (
            ('Standard', 'test-standard', 500, 512), ('Large', 'test-large', 1000, 1024),
            ('X-Large', 'test-x-large', 2000, 2048),
        )
    })
    profile = sizes.for_size(machine_size)
    plan = RunnerPlan.model_validate({**baseline, 'profile': profile.model_dump(), 'attempt': {
        **baseline['attempt'], 'attempt_id': attempt_id, 'profile_sha256': profile.fingerprint(),
    }})
    scheduling = {'nodeSelector': {'test.platform.ai/runner': 'prerequisite-fixture'}}
    admin = cluster.admin
    runtime_classes = '/apis/node.k8s.io/v1/runtimeclasses'
    with ExitStack() as cleanup:
        runtime = create(admin, runtime_classes, {
            'apiVersion': 'node.k8s.io/v1', 'kind': 'RuntimeClass', 'metadata': {'name': runtime_name},
            'handler': 'runc', 'scheduling': scheduling, 'overhead': {'podFixed': {
                'cpu': f'{profile.runtime_cpu_overhead_millis}m', 'memory': f'{profile.runtime_memory_overhead_mib}Mi',
            }},
        })
        approved = RuntimeClassExpectation(uid=runtime['metadata']['uid'], handler='runc',
                                           scheduling_sha256=scheduling_sha256(scheduling))
        cleanup.callback(delete, admin, f'{runtime_classes}/{runtime_name}', approved.uid)
        namespace, account, policy, quota, job = build_sandbox_bundle(profile, plan.attempt)
        namespace_name = namespace['metadata']['name']
        ns_path = f'/api/v1/namespaces/{namespace_name}'
        policies = f'/apis/networking.k8s.io/v1/namespaces/{namespace_name}/networkpolicies'
        created = create(admin, '/api/v1/namespaces', bind_manifest(namespace, plan, None))
        namespace_uid = created['metadata']['uid']
        cleanup.callback(delete, admin, ns_path, namespace_uid)
        guards = [created]
        for path, manifest in ((f'{ns_path}/serviceaccounts', account), (policies, policy),
                               (f'{ns_path}/resourcequotas', quota)):
            guards.append(create(admin, path, bind_manifest(manifest, plan, namespace_uid)))
        receipts = tuple(OwnedResource(kind=guard['kind'], name=guard['metadata']['name'],
                                       uid=guard['metadata']['uid']) for guard in guards)
        token = _reader_token(admin, namespace_name, runtime_name, cleanup)
        bind_manifest(job, plan, namespace_uid)
        connection = ClusterConnection(server=cluster.server, ca_pem=Path(cluster.ca_file).read_text())
        with KubernetesTransport(plan, connection, lambda: token, lambda *args, **kwargs: False) as reader:
            deadline = time.monotonic() + 20
            while True:
                try:
                    inspect_prerequisites(reader, plan, receipts, approved)
                    break
                except ClusterTransportError as error:
                    pending = {'QUOTA_NOT_OBSERVED', 'PREREQUISITE_READ_FAILED', 'CLUSTER_READ_REJECTED',
                               'RUNTIME_CLASS_READ_REJECTED', 'NETWORK_POLICY_LIST_REJECTED'}
                    if error.code not in pending or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.2)
            verify_profile_admission(admin, cleanup, sizes, plan, job)
            _verify_admitted_workload(admin, ns_path, job)
            extra = deepcopy(policy)
            extra['metadata']['name'] = 'unexpected-policy'
            create(admin, policies, extra)
            with pytest.raises(ClusterTransportError, match='NETWORK_POLICY_INVENTORY_MISMATCH') as error:
                inspect_prerequisites(reader, plan, receipts, approved)
            assert error.value.outcome == 'READ_FAILED'
        if machine_size == 'Standard':
            verify_runtimeclass_protection(admin, sizes, runtime)
            admitted = verify_pod_deadline_admission(admin, cleanup, plan, job)
            job_receipt = OwnedResource(kind='Job', name='agent', uid=admitted['metadata']['uid'])
            with KubernetesTransport(plan, connection, lambda: token, lambda *_: False) as reader:
                deadline = time.monotonic() + 15
                while True:
                    observed = inspect_job(reader, plan, (*receipts, job_receipt))
                    if observed == Inspection('PENDING', 'POD_UNSCHEDULABLE'):
                        break
                    assert observed.reason in ('OWNED_POD_NOT_OBSERVED', 'JOB_PRESENT_NOT_AGENT_READINESS',
                                               'JOB_CHANGED_DURING_INSPECTION'), observed
                    assert time.monotonic() < deadline, observed
                    time.sleep(0.2)
                wrong = job_receipt.model_copy(update={'uid': 'foreign-uid'})
                assert inspect_job(reader, plan, (*receipts, wrong)) == Inspection('UNKNOWN', 'JOB_IDENTITY_MISMATCH')
                with pytest.raises(ClusterTransportError, match='PATH_OUTSIDE_PLAN'):
                    reader.job_pods('uid,unrelated=true')


def test_disposable_cluster_enforces_runner_network_policy_at_admission(cluster):
    plan = make_plan()
    namespace, _, policy, _, _ = build_sandbox_bundle(plan.profile, plan.attempt)
    namespace_name = namespace['metadata']['name']
    ordinary_namespace = f'ordinary-network-{uuid4().hex}'
    policies = f'/apis/networking.k8s.io/v1/namespaces/{namespace_name}/networkpolicies'
    admin = cluster.admin
    with ExitStack() as cleanup:
        for name in (namespace_name, ordinary_namespace):
            # Scope comes from the reserved namespace name, even without its labels.
            result = create(admin, '/api/v1/namespaces', {
                'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': name},
            })
            cleanup.callback(delete, admin, f'/api/v1/namespaces/{name}', result['metadata']['uid'])
        install_admission_policy(admin, cleanup, 'sandbox-network-admission.yaml')

        extra = deepcopy(policy)
        extra['metadata']['name'] = 'extra'
        deadline = time.monotonic() + 20
        while True:
            response = admin.post(f'{policies}?dryRun=All', json=extra)
            if response.status_code != 201:
                break
            if time.monotonic() >= deadline:
                pytest.fail('Runner network admission did not become effective.')
            time.sleep(0.2)
        _assert_network_admission_denied(response)

        created = create(admin, policies, policy)
        policy_path = f'{policies}/deny-all'
        for change in ({'egress': [{}]}, {'ingress': [{}]}, {'policyTypes': ['Ingress']},
                       {'podSelector': {'matchLabels': {'app': 'one'}}}):
            response = admin.patch(f'{policy_path}?dryRun=All', json={'spec': change},
                                   headers={'Content-Type': 'application/merge-patch+json'})
            _assert_network_admission_denied(response)
        assert admin.get(policy_path).json()['metadata']['uid'] == created['metadata']['uid']

        extra['metadata']['namespace'] = ordinary_namespace
        ordinary = f'/apis/networking.k8s.io/v1/namespaces/{ordinary_namespace}/networkpolicies'
        assert create(admin, f'{ordinary}?dryRun=All', extra)['metadata']['name'] == 'extra'

        delete(admin, policy_path, created['metadata']['uid'])


def _assert_network_admission_denied(response):
    assert response.status_code == 403, response.text
    assert 'Runner namespaces require the single deny-all' in response.json()['message']


def test_disposable_cluster_fences_job_to_current_namespace_identity(cluster):
    plan = make_plan()
    plan = plan.model_copy(update={'deadline_at': plan.requested_at + 300})
    namespace, *_, job = build_sandbox_bundle(plan.profile, plan.attempt)
    job['spec']['activeDeadlineSeconds'] = 60
    bind_manifest(namespace, plan)
    name = namespace['metadata']['name']
    namespaces = '/api/v1/namespaces'
    namespace_path = f'{namespaces}/{name}'
    jobs = f'/apis/batch/v1/namespaces/{name}/jobs'
    admin = cluster.admin
    with ExitStack() as cleanup:
        install_admission_policy(admin, cleanup, 'sandbox-job-admission.yaml')
        install_admission_policy(admin, cleanup, 'sandbox-namespace-admission.yaml')
        with ExitStack() as original_namespace:
            original = create(admin, namespaces, namespace)
            original_uid = original['metadata']['uid']
            original_namespace.callback(delete, admin, namespace_path, original_uid)
            deadline = time.monotonic() + 20
            while True:
                response = admin.post(f'{jobs}?dryRun=All', json=job)
                if response.status_code != 201:
                    break
                if time.monotonic() >= deadline:
                    pytest.fail('Runner Job admission did not become effective.')
                time.sleep(0.2)
            _assert_job_binding_denied(response)
            bind_manifest(job, plan, original_uid)
            assert create(admin, f'{jobs}?dryRun=All', job)['metadata']['name'] == 'agent'
            drift = deepcopy(job)
            del drift['spec']['template']['metadata']['annotations']['platform.ai/namespace-uid']
            _assert_job_binding_denied(admin.post(f'{jobs}?dryRun=All', json=drift))
            overlong = deepcopy(job)
            overlong['spec']['activeDeadlineSeconds'] = plan.profile.deadline_seconds
            _assert_job_deadline_denied(admin.post(f'{jobs}?dryRun=All', json=overlong))
            _verify_namespace_binding_is_immutable(admin, namespace_path)

        stale_job = deepcopy(job)
        replacement = create(admin, namespaces, namespace)
        replacement_uid = replacement['metadata']['uid']
        cleanup.callback(delete, admin, namespace_path, replacement_uid)
        assert replacement_uid != original_uid
        bind_manifest(job, plan, replacement_uid)
        job['spec']['suspend'] = True
        deadline = time.monotonic() + 20
        while True:
            response = admin.post(f'{jobs}?dryRun=All', json=job)
            if response.status_code == 201:
                break
            _assert_job_binding_denied(response)
            if time.monotonic() >= deadline:
                pytest.fail('Runner Job admission did not observe the replacement namespace.')
            time.sleep(0.2)
        _assert_job_binding_denied(admin.post(f'{jobs}?dryRun=All', json=stale_job))
        create(admin, jobs, job)
        headers = {'Content-Type': 'application/merge-patch+json'}
        response = admin.patch(f'{jobs}/agent?dryRun=All',
                               json={'metadata': {'annotations': {'test.platform.ai/fixture': 'allowed'}}},
                               headers=headers)
        assert response.status_code == 200, response.text
        for field, value in (('namespace-uid', original_uid),
                             ('plan-sha256', '1' * 64), ('profile-sha256', '2' * 64), ('deadline-at', '1')):
            patch = {'metadata': {'annotations': {f'platform.ai/{field}': value}}}
            response = admin.patch(f'{jobs}/agent?dryRun=All', json=patch, headers=headers)
            _assert_job_binding_denied(response)

        for spec in ({'activeDeadlineSeconds': 61}, {'activeDeadlineSeconds': None}, {'suspend': False}):
            response = admin.patch(f'{jobs}/agent?dryRun=All', json={'spec': spec}, headers=headers)
            _assert_job_deadline_denied(response)
        response = admin.patch(f'{jobs}/agent?dryRun=All', json={'spec': {'activeDeadlineSeconds': 30}},
                               headers=headers)
        assert response.status_code == 200, response.text
        _verify_expired_job_cannot_backdate_creation(admin, cleanup)


def _assert_job_binding_denied(response):
    assert response.status_code == 403, response.text
    assert 'Runner Job does not match the current namespace and its bound plan' in response.json()['message']


def _assert_job_deadline_denied(response):
    assert response.status_code == 403, response.text
    assert 'Runner Job duration must fit the server-observed attempt deadline' in response.json()['message']


def _verify_expired_job_cannot_backdate_creation(admin, cleanup):
    now = int(time.time())
    plan = make_plan('expired-runner-fixture').model_copy(update={
        'requested_at': now - 120, 'deadline_at': now - 60,
    })
    namespace, *_, job = build_sandbox_bundle(plan.profile, plan.attempt)
    created = create(admin, '/api/v1/namespaces', bind_manifest(namespace, plan))
    name, uid = created['metadata']['name'], created['metadata']['uid']
    cleanup.callback(delete, admin, f'/api/v1/namespaces/{name}', uid)
    job['spec']['activeDeadlineSeconds'] = 1
    bind_manifest(job, plan, uid)
    jobs = f'/apis/batch/v1/namespaces/{name}/jobs?dryRun=All'
    _assert_job_deadline_denied(admin.post(jobs, json=job))
    job['metadata']['creationTimestamp'] = '1970-01-02T00:00:00Z'
    _assert_job_deadline_denied(admin.post(jobs, json=job))


def _verify_namespace_binding_is_immutable(admin, path):
    headers = {'Content-Type': 'application/merge-patch+json'}
    changes = (
        {'annotations': {'platform.ai/plan-sha256': '1' * 64}},
        {'annotations': {'platform.ai/profile-sha256': None}},
        {'annotations': {'platform.ai/deadline-at': '1'}},
        {'labels': {'platform.ai/tenant': 'changed'}},
        {'labels': {'pod-security.kubernetes.io/enforce': 'baseline'}},
        {'labels': {'pod-security.kubernetes.io/enforce-version': None}},
    )
    deadline = time.monotonic() + 20
    while True:
        probe = admin.patch(f'{path}?dryRun=All', json={'metadata': changes[0]}, headers=headers)
        if probe.status_code != 200:
            break
        if time.monotonic() >= deadline:
            pytest.fail('Runner Namespace admission did not become effective.')
        time.sleep(0.2)
    for change in changes:
        response = admin.patch(path, json={'metadata': change}, headers=headers)
        assert response.status_code == 403, response.text
        assert 'Runner Namespace plan annotations, identity labels' in response.json()['message']
    response = admin.patch(path, json={'metadata': {'annotations': {'test.platform.ai/fixture': 'allowed'}}},
                           headers=headers)
    assert response.status_code == 200, response.text

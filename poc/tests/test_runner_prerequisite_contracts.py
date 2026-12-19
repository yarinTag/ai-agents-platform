"""Recorded Kubernetes prerequisite and workload observation contracts."""
from copy import deepcopy

import pytest

from governance.sandbox_manifests import build_sandbox_bundle
from poc.tests.test_runner_journal import make_plan
from runner.kubernetes_inspect import Inspection, inspect_job
from runner.kubernetes_prerequisites import RuntimeClassExpectation, inspect_prerequisites, scheduling_sha256
from runner.kubernetes_protocol import ClusterTransportError, bind_manifest
from runner.models import OwnedResource, RunnerMachineProfiles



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

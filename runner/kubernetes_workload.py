"""Read-only current ownership checks for a separately attested workload."""
import json

from governance.sandbox_manifests import build_sandbox_bundle
from .kubernetes_prerequisites import resource_quantities
from .kubernetes_protocol import bind_manifest, resource_receipt
from .kubernetes_transport import KubernetesTransport
from .models import OwnedResource, validate_plan
from .workload_input_identity import WorkloadInputDenied


def _active(body):
    return isinstance(body, dict) and isinstance(body.get('metadata'), dict) and body['metadata'].get('deletionTimestamp') is None


def _same_json(observed, expected):
    return json.dumps(observed, sort_keys=True) == json.dumps(expected, sort_keys=True)


def matches_job_deadline(observed, expected):
    # Job duration may be shortened to fit the remaining absolute lifetime.
    # The Pod's independent cap remains exactly the installation profile.
    duration = observed.get('activeDeadlineSeconds')
    return (type(duration) is int and
            0 < duration <= expected['activeDeadlineSeconds'])


def matches_workload_spec(observed, expected):
    """Compare the isolation-sensitive Job template and resulting Pod fields."""
    if (any(observed.get(key, False) is not False for key in
            ('hostNetwork', 'hostPID', 'hostIPC', 'shareProcessNamespace'))
            or observed.get('automountServiceAccountToken') is not False
            or observed.get('enableServiceLinks') is not False
            or any(not _same_json(observed.get(key), expected[key]) for key in
                   ('os', 'runtimeClassName', 'serviceAccountName', 'restartPolicy',
                    'activeDeadlineSeconds', 'terminationGracePeriodSeconds', 'securityContext', 'volumes'))
            or any(observed.get(key) for key in ('initContainers', 'ephemeralContainers', 'resourceClaims',
                                                'hostAliases', 'imagePullSecrets'))
            or observed.get('hostUsers', True) is not True
            or observed.get('resources') not in (None, {})):
        return False
    containers = observed.get('containers')
    if not isinstance(containers, list) or len(containers) != 1:
        return False
    expected_container, = expected['containers']
    actual_container, = containers
    container = dict(actual_container)
    # The API supplies these container defaults on read-back.
    if (container.pop('terminationMessagePath', '/dev/termination-log') != '/dev/termination-log'
            or container.pop('terminationMessagePolicy', 'File') != 'File'):
        return False
    resources = container.pop('resources', {})
    expected_fields = {key: value for key, value in expected_container.items() if key != 'resources'}
    return (_same_json(container, expected_fields)
            and set(resources) == {'requests', 'limits'}
            and all(resource_quantities(resources[key]) == resource_quantities(expected_container['resources'][key])
                    for key in ('requests', 'limits')))


def verify_workload_objects(reader, plan, resources, claim, *, container_id=None):
    """Compare live Kubernetes ownership, without treating Pod phase as VM attestation."""
    plan = validate_plan(plan)
    if (claim.organization_id, claim.attempt_id, claim.plan_sha256) != (
            plan.attempt.organization_id, plan.attempt.attempt_id, plan.fingerprint()):
        raise WorkloadInputDenied('WORKLOAD_INPUT_CLUSTER_PLAN_MISMATCH')
    resources = tuple(OwnedResource.model_validate(item.model_dump()) for item in resources)
    if tuple(item.kind for item in resources) != ('Namespace', 'ServiceAccount', 'NetworkPolicy', 'ResourceQuota', 'Job'):
        raise WorkloadInputDenied('WORKLOAD_INPUT_OWNED_JOB_REQUIRED')
    namespace, _, _, _, job = resources
    if (namespace.uid, job.uid) != (claim.namespace_uid, claim.job_uid):
        raise WorkloadInputDenied('WORKLOAD_INPUT_RESOURCE_BINDING_MISMATCH')
    ns_manifest, _, _, _, job_manifest = build_sandbox_bundle(plan.profile, plan.attempt)
    bind_manifest(ns_manifest, plan)
    bind_manifest(job_manifest, plan, namespace.uid)
    path = f'/api/v1/namespaces/{namespace.name}'
    try:
        ns = reader.get(path)
        job_object = reader.get(f'/apis/batch/v1/namespaces/{namespace.name}/jobs/{job.name}')
        pod = reader.workload_pod(claim.pod_name)
        if (not all(_active(item) for item in (ns, job_object, pod)) or ns.get('status', {}).get('phase') != 'Active'
                or resource_receipt(ns, ns_manifest) != namespace
                or resource_receipt(job_object, job_manifest) != job):
            raise WorkloadInputDenied('WORKLOAD_INPUT_CLUSTER_OWNERSHIP_CHANGED')
        spec = job_object['spec']
        if (not matches_job_deadline(spec, job_manifest['spec'])
                or spec.get('suspend', False) is not False or spec.get('managedBy', 'kubernetes.io/job-controller') != 'kubernetes.io/job-controller'
                or any(type(spec.get(field)) is not int or spec[field] != expected
                       for field, expected in (('backoffLimit', 0), ('completions', 1), ('parallelism', 1)))
                or any(item.get('status') == 'True' and item.get('type') in ('Complete', 'Failed', 'FailureTarget', 'SuccessCriteriaMet')
                       for item in job_object.get('status', {}).get('conditions', []))):
            raise WorkloadInputDenied('WORKLOAD_INPUT_JOB_OUTSIDE_PLAN')
        meta = pod['metadata']
        if (pod.get('apiVersion') != 'v1' or pod.get('kind') != 'Pod'
                or (meta.get('name'), meta.get('namespace'), meta.get('uid')) != (claim.pod_name, namespace.name, claim.pod_uid)
                or pod.get('status', {}).get('phase') != 'Running'):
            raise WorkloadInputDenied('WORKLOAD_INPUT_POD_IDENTITY_MISMATCH')
        owners = meta.get('ownerReferences')
        if (not isinstance(owners, list) or len(owners) != 1
                or any(owners[0].get(key) != value for key, value in {
                    'apiVersion': 'batch/v1', 'kind': 'Job', 'name': job.name, 'uid': job.uid}.items())
                or owners[0].get('controller') is not True):
            raise WorkloadInputDenied('WORKLOAD_INPUT_POD_JOB_MISMATCH')
        expected = job_manifest['spec']['template']['metadata']
        if any(meta.get(field, {}).get(key) != value for field in ('labels', 'annotations')
               for key, value in expected[field].items()):
            raise WorkloadInputDenied('WORKLOAD_INPUT_POD_METADATA_MISMATCH')
        pod_spec = pod['spec']
        template = job_manifest['spec']['template']['spec']
        if (pod_spec.get('nodeName') != claim.node_name
                or not matches_workload_spec(spec['template']['spec'], template)
                or not matches_workload_spec(pod_spec, template)):
            raise WorkloadInputDenied('WORKLOAD_INPUT_POD_PLACEMENT_MISMATCH')
        if container_id is not None:
            statuses = pod['status'].get('containerStatuses')
            if (not isinstance(statuses, list) or len(statuses) != 1
                    or statuses[0].get('name') != 'agent' or statuses[0].get('containerID') != container_id
                    or statuses[0].get('started') is not True
                    or type(statuses[0].get('restartCount')) is not int or statuses[0]['restartCount'] != 0
                    or not statuses[0].get('state', {}).get('running', {}).get('startedAt')):
                raise WorkloadInputDenied('ENGINE_START_CONTAINER_MISMATCH')
    except WorkloadInputDenied:
        raise
    except Exception:
        raise WorkloadInputDenied('WORKLOAD_INPUT_CLUSTER_OBSERVATION_FAILED') from None
    return True


class KubernetesWorkloadObserver:
    def __init__(self, connection, token_provider):
        self.connection, self.token_provider = connection, token_provider

    def __call__(self, plan, resources, claim):
        with KubernetesTransport(plan, self.connection, self.token_provider, lambda *_: False) as transport:
            return verify_workload_objects(transport, plan, resources, claim)

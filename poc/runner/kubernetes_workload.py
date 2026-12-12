"""Read-only current ownership checks for a separately attested workload."""
from governance.sandbox_manifests import build_sandbox_bundle
from .kubernetes_protocol import bind_manifest, resource_receipt
from .kubernetes_transport import KubernetesTransport
from .models import OwnedResource, validate_plan
from .workload_input_identity import WorkloadInputDenied


def _active(body):
    return isinstance(body, dict) and isinstance(body.get('metadata'), dict) and body['metadata'].get('deletionTimestamp') is None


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
        if (spec.get('suspend', False) is not False or spec.get('managedBy', 'kubernetes.io/job-controller') != 'kubernetes.io/job-controller'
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
        containers = pod_spec.get('containers')
        template = job_manifest['spec']['template']['spec']
        if (pod_spec.get('runtimeClassName') != plan.profile.runtime_class or pod_spec.get('nodeName') != claim.node_name
                or pod_spec.get('serviceAccountName') != 'sandbox' or pod_spec.get('automountServiceAccountToken') is not False
                or any(pod_spec.get(field, False) is not False for field in ('hostNetwork', 'hostPID', 'hostIPC'))
                or pod_spec.get('volumes') != template['volumes']
                or pod_spec.get('initContainers') or pod_spec.get('ephemeralContainers')
                or not isinstance(containers, list) or len(containers) != 1
                or containers[0].get('name') != 'agent' or containers[0].get('image') != plan.profile.image
                or containers[0].get('volumeMounts') != template['containers'][0]['volumeMounts']):
            raise WorkloadInputDenied('WORKLOAD_INPUT_POD_PLACEMENT_MISMATCH')
        expected_security = template['containers'][0]['securityContext']
        security = containers[0].get('securityContext', {})
        if any(type(security.get(key)) is not type(value) or security.get(key) != value
               for key, value in expected_security.items()):
            raise WorkloadInputDenied('WORKLOAD_INPUT_POD_SECURITY_MISMATCH')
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

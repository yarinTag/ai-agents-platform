"""Read-only Kubernetes ownership reconciliation. Never starts or deletes a Job."""
from dataclasses import dataclass
from typing import Protocol

from governance.sandbox_manifests import build_sandbox_bundle
from .kubernetes_protocol import bind_manifest, resource_receipt
from .kubernetes_workload import matches_job_deadline, matches_workload_spec
from .models import OwnedResource, RunnerPlan, validate_plan


class ClusterReader(Protocol):
    def get(self, path: str) -> dict | None:
        """Return decoded object; None ONLY for an authenticated API HTTP 404.

        Implementations must enforce trusted TLS/cluster identity, no redirects,
        bounded response/timeouts and no environment credential fallback. Other
        errors must raise. No transport implementation is activated in this slice.
        """
        ...

    def job_pods(self, job_uid: str) -> dict:
        """Return a bounded PodList selected by the acknowledged Job UID."""
        ...


@dataclass(frozen=True)
class Inspection:
    status: str
    reason: str


def _conditions(status):
    return {item['type']: item for item in status.get('conditions', [])
            if item.get('status') == 'True'}


def _job_status(job):
    if job['metadata'].get('deletionTimestamp'):
        return Inspection('PRESENT', 'JOB_DELETION_REQUESTED')
    conditions = _conditions(job.get('status', {}))
    failed = bool({'Failed', 'FailureTarget'} & conditions.keys())
    succeeded = bool({'Complete', 'SuccessCriteriaMet'} & conditions.keys())
    if failed and succeeded:
        return Inspection('UNKNOWN', 'CONTRADICTORY_JOB_CONDITIONS')
    if 'Failed' in conditions:
        reason = 'JOB_DEADLINE_EXCEEDED' if conditions['Failed'].get('reason') == 'DeadlineExceeded' else 'JOB_FAILED'
        return Inspection('TERMINAL', reason)
    if 'Complete' in conditions:
        return Inspection('TERMINAL', 'JOB_COMPLETE_NOT_CLEANUP_PROOF')
    if failed or succeeded:
        return Inspection('PRESENT', 'JOB_TERMINATION_PENDING')
    if job['spec'].get('suspend') is True:
        return Inspection('PRESENT', 'JOB_SUSPENDED')
    return None


def _inspect_pod(body, namespace, job, template):
    metadata = body['metadata']
    if ((body.get('apiVersion'), body.get('kind')) != ('v1', 'PodList') or metadata.get('continue')
            or metadata.get('remainingItemCount') not in (None, 0)):
        return Inspection('UNKNOWN', 'INCOMPLETE_POD_INVENTORY')
    pods = body['items']
    if not isinstance(pods, list) or len(pods) > 1:
        return Inspection('UNKNOWN', 'AMBIGUOUS_POD_INVENTORY')
    if not pods:
        return Inspection('PENDING', 'OWNED_POD_NOT_OBSERVED')
    pod, = pods
    meta = pod['metadata']
    owner, = meta['ownerReferences']
    # Items in a typed PodList can omit their own TypeMeta.
    if ((pod.get('apiVersion', 'v1'), pod.get('kind', 'Pod'), meta.get('namespace')) != ('v1', 'Pod', namespace)
            or not isinstance(meta.get('uid'), str) or not meta['uid'] or
            (owner.get('apiVersion'), owner.get('kind'), owner.get('name'), owner.get('uid')) !=
            ('batch/v1', 'Job', job.name, job.uid) or owner.get('controller') is not True):
        return Inspection('UNKNOWN', 'POD_IDENTITY_MISMATCH')
    if not _template_metadata_matches(meta, template['metadata']):
        return Inspection('UNKNOWN', 'POD_METADATA_MISMATCH')
    if not matches_workload_spec(pod['spec'], template['spec']):
        return Inspection('UNKNOWN', 'POD_TEMPLATE_MISMATCH')
    status = pod.get('status', {})
    if status.get('reason') == 'NodeLost':
        return Inspection('UNKNOWN', 'POD_NODE_LOST')
    if status.get('reason') == 'Evicted':
        return Inspection('PRESENT', 'POD_EVICTED_AWAITING_JOB')
    if meta.get('deletionTimestamp'):
        return Inspection('PRESENT', 'POD_DELETION_REQUESTED')
    if any(item.get('type') == 'PodScheduled' and item.get('status') == 'False'
           and item.get('reason') == 'Unschedulable' for item in status.get('conditions', [])):
        return Inspection('PENDING', 'POD_UNSCHEDULABLE')
    statuses = status.get('containerStatuses', [])
    if len(statuses) == 1 and statuses[0].get('name') == 'agent':
        waiting = statuses[0].get('state', {}).get('waiting', {}).get('reason')
        if waiting in ('ErrImagePull', 'ImagePullBackOff', 'InvalidImageName'):
            return Inspection('PENDING', 'POD_IMAGE_UNAVAILABLE')
    return Inspection('PRESENT', 'JOB_PRESENT_NOT_AGENT_READINESS')


def _template_metadata_matches(actual, expected):
    return all(actual.get(field, {}).get(key) == value for field in ('labels', 'annotations')
               for key, value in expected[field].items())


def inspect_job(reader: ClusterReader, plan: RunnerPlan,
                owned: tuple[OwnedResource, ...]) -> Inspection:
    """UIDs are required; labels and names alone never establish ownership.

    Absence is diagnostic, never proof of process termination or Released.
    """
    plan = validate_plan(plan)
    resources = tuple(OwnedResource.model_validate(item.model_dump()) for item in owned)
    manifests = build_sandbox_bundle(plan.profile, plan.attempt)
    namespace_manifest = bind_manifest(manifests[0], plan)
    namespace = namespace_manifest['metadata']['name']
    namespaces = [item for item in resources if item.kind == 'Namespace' and item.name == namespace]
    jobs = [item for item in resources if item.kind == 'Job' and item.name == 'agent']
    if len(namespaces) != 1 or len(jobs) != 1:
        return Inspection('UNKNOWN', 'MISSING_UID_RECEIPTS')
    try:
        namespace_path = f'/api/v1/namespaces/{namespace}'
        ns = reader.get(namespace_path)
        if ns is None:
            return Inspection('ABSENT', 'NAMESPACE_ABSENT_NOT_TERMINATION_PROOF')
        if resource_receipt(ns, namespace_manifest) != namespaces[0]:
            return Inspection('UNKNOWN', 'NAMESPACE_UID_MISMATCH')
        if ns.get('status', {}).get('phase') != 'Active' or ns['metadata'].get('deletionTimestamp'):
            return Inspection('UNKNOWN', 'NAMESPACE_NOT_ACTIVE')
        job_path = f'/apis/batch/v1/namespaces/{namespace}/jobs/agent'
        job = reader.get(job_path)
        if job is None:
            return Inspection('ABSENT', 'JOB_ABSENT_NOT_TERMINATION_PROOF')
        expected = bind_manifest(manifests[-1], plan, namespaces[0].uid)
        if resource_receipt(job, expected) != jobs[0]:
            return Inspection('UNKNOWN', 'JOB_IDENTITY_MISMATCH')
        template = expected['spec']['template']
        spec = job['spec']
        if (not matches_job_deadline(spec, expected['spec'])
                or not _template_metadata_matches(spec['template']['metadata'], template['metadata'])
                or not matches_workload_spec(spec['template']['spec'], template['spec'])
                or spec.get('managedBy', 'kubernetes.io/job-controller') != 'kubernetes.io/job-controller'
                or any(type(spec.get(key)) is not int or spec[key] != expected['spec'][key]
                       for key in ('backoffLimit', 'completions', 'parallelism'))):
            return Inspection('UNKNOWN', 'JOB_TEMPLATE_NOT_EXACT')
        observed = _job_status(job)
        if observed is None:
            observed = _inspect_pod(reader.job_pods(jobs[0].uid), namespace, jobs[0], template)
        current_job = reader.get(job_path)
        version = job['metadata'].get('resourceVersion')
        if (not isinstance(version, str) or not version or current_job is None
                or resource_receipt(current_job, expected) != jobs[0]
                or current_job['metadata'].get('resourceVersion') != version):
            return Inspection('UNKNOWN', 'JOB_CHANGED_DURING_INSPECTION')
        current_ns = reader.get(namespace_path)
        if (current_ns is None or resource_receipt(current_ns, namespace_manifest) != namespaces[0]
                or current_ns.get('status', {}).get('phase') != 'Active' or current_ns['metadata'].get('deletionTimestamp')):
            return Inspection('UNKNOWN', 'NAMESPACE_CHANGED_DURING_INSPECTION')
        return observed
    except Exception:
        # Provider bodies/credentials are never persisted or emitted here.
        return Inspection('UNKNOWN', 'CLUSTER_READ_FAILED')

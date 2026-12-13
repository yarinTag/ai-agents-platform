"""Journal-first Stop/Delete dispatch, isolated from startup and workflow execution."""
import json
from dataclasses import dataclass

from governance.sandbox_manifests import build_sandbox_bundle
from storage.runner_postgres import RunnerConflict
from .kubernetes_api import KubernetesApiError
from .models import OwnedResource, RunnerPlan


@dataclass(frozen=True)
class CleanupResult:
    state: str
    reason: str


def resource_path(namespace, resource):
    if resource.kind == 'Namespace':
        return f'/api/v1/namespaces/{namespace}'
    prefixes = {'ServiceAccount': '/api/v1', 'ResourceQuota': '/api/v1',
                'NetworkPolicy': '/apis/networking.k8s.io/v1', 'Job': '/apis/batch/v1'}
    collections = {'ServiceAccount': 'serviceaccounts', 'ResourceQuota': 'resourcequotas',
                   'NetworkPolicy': 'networkpolicies', 'Job': 'jobs'}
    return f'{prefixes[resource.kind]}/namespaces/{namespace}/{collections[resource.kind]}/{resource.name}'


def _identity(document, resource, manifest):
    metadata = document.get('metadata')
    if not isinstance(metadata, dict) or document.get('kind') != resource.kind:
        raise KubernetesApiError('RESOURCE_IDENTITY_MISMATCH')
    labels = metadata.get('labels')
    expected = manifest['metadata']
    if (metadata.get('uid') != resource.uid or metadata.get('name') != resource.name
            or metadata.get('namespace') != expected.get('namespace')
            or not isinstance(labels, dict)
            or any(labels.get(key) != value for key, value in expected['labels'].items())):
        raise KubernetesApiError('RESOURCE_IDENTITY_MISMATCH')


def dispatch_expired_job(cleanup, api, org, attempt, *, authorize):
    """Stop the acknowledged Job of an expired attempt through the normal UID fence."""
    row = cleanup.journal.get(org, attempt)
    jobs = [OwnedResource.model_validate(item) for item in json.loads(row['resources_json'])
            if item.get('kind') == 'Job']
    if len(jobs) != 1:
        raise RunnerConflict('Deadline Stop requires one acknowledged Job UID.')
    return dispatch_cleanup(cleanup, api, org, attempt, row['revision'], 'Stop', jobs[0],
                            authorize=authorize, expired_only=True)


def dispatch_cleanup(cleanup, api, org, attempt, revision, operation, resource, *, authorize,
                     expired_only=False):
    """The trusted caller supplies current cleanup policy, separate from run grants.

    Stop and Delete both request foreground deletion for an exact Job UID. Guard
    resources require an undispatched Start or independent termination evidence
    and observed Job removal. API acceptance does not settle termination or release.
    """
    if (not isinstance(resource, OwnedResource) or operation not in {'Stop', 'Delete'}
            or (operation == 'Stop' and resource.kind != 'Job') or type(revision) is not int
            or type(expired_only) is not bool or (expired_only and operation != 'Stop')):
        raise RunnerConflict('Exact cleanup resource, operation and revision required.')
    resource = OwnedResource.model_validate(resource.model_dump())
    row = cleanup.journal.get(org, attempt)
    if row['revision'] != revision:
        raise RunnerConflict('Stale cleanup revision.')
    plan = RunnerPlan.model_validate_json(row['plan_json'])
    owned = [OwnedResource.model_validate(item) for item in json.loads(row['resources_json'])]
    manifests = build_sandbox_bundle(plan.profile, plan.attempt)
    expected = {(item['kind'], item['metadata']['name']): item for item in manifests}
    namespace = manifests[0]['metadata']['name']
    parents = [item for item in owned if item.kind == 'Namespace' and item.name == namespace]
    if (api.installation_id != row['installation_id'] or len(parents) != 1
            or (resource.kind, resource.name) not in expected):
        raise RunnerConflict('Cleanup cluster, parent UID or immutable target does not match.')
    if cleanup.trust is not None and api.connection_sha256 != cleanup.trust.cluster_connection_sha256:
        raise RunnerConflict('Cleanup connection differs from the approved cluster.')
    if resource.kind != 'Job':
        cleanup.check_guard(org, attempt, revision)
    def require_authorization():
        decision = authorize(plan, operation, resource)
        if decision is False or (expired_only and decision is not True):
            raise RunnerConflict('Current cleanup policy denied.')

    require_authorization()
    claim = cleanup.begin(org, attempt, revision, operation, resource, expired_only=expired_only)
    args = (org, attempt, claim['cleanup_id'], claim['operation_token'])
    dispatched = False
    try:
        parent = api.get(resource_path(namespace, parents[0]))
        if parent is None:
            cleanup.finish(*args, outcome='NOT_DISPATCHED')
            return CleanupResult('NOT_DISPATCHED', 'NAMESPACE_ABSENT_NOT_TERMINATION_PROOF')
        _identity(parent, parents[0], expected[('Namespace', namespace)])
        if resource.kind != 'Job':
            job = next((item for item in owned if item.kind == 'Job'), None)
            if job is not None and api.get(resource_path(namespace, job)) is not None:
                cleanup.finish(*args, outcome='NOT_DISPATCHED')
                return CleanupResult('NOT_DISPATCHED', 'OWNED_JOB_STILL_PRESENT')
        target = parent if resource.kind == 'Namespace' else api.get(resource_path(namespace, resource))
        if target is None:
            cleanup.finish(*args, outcome='NOT_DISPATCHED')
            return CleanupResult('NOT_DISPATCHED', 'RESOURCE_ABSENT_NOT_TERMINATION_PROOF')
        if resource.kind != 'Namespace':
            _identity(target, resource, expected[(resource.kind, resource.name)])
        require_authorization()
        cleanup.require_dispatch(*args)
        dispatched = True
        uid = api.delete(resource_path(namespace, resource), resource)
        cleanup.finish(*args, outcome='REQUEST_ACCEPTED', acknowledged_uid=uid)
        return CleanupResult('REQUEST_ACCEPTED', 'DELETE_ACCEPTED_NOT_TERMINATION_PROOF')
    except Exception:
        # A failure after the dispatch boundary is ambiguous, including an invalid
        # acknowledgement or a database error while committing the receipt.
        outcome = 'UNKNOWN' if dispatched else 'NOT_DISPATCHED'
        try:
            cleanup.finish(*args, outcome=outcome)
        except Exception:
            return CleanupResult('UNKNOWN', 'CLEANUP_JOURNAL_UNCONFIRMED')
        return CleanupResult(outcome, 'CLEANUP_DISPATCH_UNCONFIRMED' if dispatched else 'CLEANUP_PREFLIGHT_FAILED')

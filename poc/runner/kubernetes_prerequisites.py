"""Read-only comparison against an approved cluster and durable guard UIDs."""
import hashlib
import json
import re
from fractions import Fraction

from pydantic import Field

from governance.sandbox_manifests import build_sandbox_bundle
from governance.sandbox_profile import FrozenContract
from .kubernetes_protocol import ClusterTransportError, bind_manifest, resource_receipt
from .models import Identifier, OwnedResource, validate_plan

PREREQUISITES = ('Namespace', 'ServiceAccount', 'NetworkPolicy', 'ResourceQuota')
_QUANTITY = re.compile(r'([0-9]+(?:\.[0-9]+)?)([eE][+-]?[0-9]{1,2}|[numkMGTPE]|[KMGTPE]i)?')


class RuntimeClassExpectation(FrozenContract):
    """Values pinned by the operator for one installed RuntimeClass."""
    uid: Identifier
    handler: str = Field(pattern=r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')
    scheduling_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


def scheduling_sha256(value):
    if not isinstance(value, dict) or set(value) - {'nodeSelector', 'tolerations'}:
        raise ValueError('Unsupported RuntimeClass scheduling shape.')
    selectors, tolerations = value.get('nodeSelector'), value.get('tolerations', [])
    if (not isinstance(selectors, dict) or not selectors
            or any(not isinstance(key, str) or not key or not isinstance(label, str)
                   for key, label in selectors.items())
            or not isinstance(tolerations, list) or any(not isinstance(item, dict) for item in tolerations)):
        raise ValueError('RuntimeClass requires explicit node selection.')
    canonical = json.dumps({'nodeSelector': selectors, 'tolerations': tolerations},
                           sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _quantity(value):
    match = _QUANTITY.fullmatch(value) if isinstance(value, str) and len(value) <= 40 else None
    if not match:
        raise ValueError('Unsupported cluster quantity.')
    number, unit = match.groups()
    if not unit:
        return Fraction(number)
    if len(unit) > 1 and unit[0] in ('e', 'E'):
        return Fraction(number) * Fraction(10) ** int(unit[1:])
    if unit.endswith('i'):
        return Fraction(number) * 1024 ** ('KMGTPE'.index(unit[0]) + 1)
    power = {'n': -9, 'u': -6, 'm': -3, 'k': 3, 'M': 6, 'G': 9, 'T': 12, 'P': 15, 'E': 18}[unit]
    return Fraction(number) * Fraction(10) ** power


def resource_quantities(value):
    if not isinstance(value, dict):
        raise ValueError('Expected cluster quantity map.')
    return {key: _quantity(amount) for key, amount in value.items()}


def _metadata_version(body):
    metadata = body['metadata']
    version = metadata.get('resourceVersion')
    if metadata.get('deletionTimestamp') is not None or not isinstance(version, str) or not version or len(version) > 128:
        raise ValueError('Expected an active versioned resource.')
    return version


def _identity(body, manifest, owned):
    if body is None:
        raise ClusterTransportError('PREREQUISITE_ABSENT', 'READ_FAILED')
    if resource_receipt(body, manifest) != owned:
        raise ClusterTransportError('PREREQUISITE_UID_CHANGED', 'READ_FAILED')
    return _metadata_version(body)


def _network_policy(body):
    spec = body['spec']
    return (isinstance(spec, dict) and not set(spec) - {'podSelector', 'policyTypes', 'ingress', 'egress'}
            and spec.get('podSelector') == {} and spec.get('policyTypes') in (['Ingress', 'Egress'], ['Egress', 'Ingress'])
            and spec.get('ingress', []) == [] and spec.get('egress', []) == [])


def _observed_runtime(body, profile, approved):
    if (body is None or body.get('kind') != 'RuntimeClass' or body.get('apiVersion') != 'node.k8s.io/v1'
            or body['metadata'].get('name') != profile.runtime_class or body['metadata'].get('uid') != approved.uid
            or body['metadata'].get('namespace') is not None or body.get('handler') != approved.handler
            or scheduling_sha256(body.get('scheduling')) != approved.scheduling_sha256):
        raise ClusterTransportError('RUNTIME_CLASS_MISMATCH', 'READ_FAILED')
    overhead_spec = body.get('overhead', {})
    if not isinstance(overhead_spec, dict) or set(overhead_spec) - {'podFixed'}:
        raise ClusterTransportError('RUNTIME_CLASS_OVERHEAD_MISMATCH', 'READ_FAILED')
    overhead = resource_quantities(overhead_spec.get('podFixed', {}))
    if (set(overhead) - {'cpu', 'memory'} or overhead.get('cpu', 0) != Fraction(profile.runtime_cpu_overhead_millis, 1000)
            or overhead.get('memory', 0) != profile.runtime_memory_overhead_mib * 1024 ** 2):
        raise ClusterTransportError('RUNTIME_CLASS_OVERHEAD_MISMATCH', 'READ_FAILED')
    return _metadata_version(body)


def _observed_policy_list(body, expected, namespace, version):
    items = body.get('items')
    if (body.get('kind') != 'NetworkPolicyList' or body.get('apiVersion') != 'networking.k8s.io/v1'
            or body.get('metadata', {}).get('continue') not in (None, '')
            or body.get('metadata', {}).get('remainingItemCount') not in (None, 0)
            or not isinstance(items, list) or len(items) != 1):
        raise ClusterTransportError('NETWORK_POLICY_INVENTORY_MISMATCH', 'READ_FAILED')
    _metadata_version(body)
    item, = items
    metadata = item.get('metadata', {})
    if ((metadata.get('uid'), metadata.get('name'), metadata.get('namespace'))
            != (expected.uid, expected.name, namespace)
            or _metadata_version(item) != version or not _network_policy(item)):
        raise ClusterTransportError('NETWORK_POLICY_INVENTORY_MISMATCH', 'READ_FAILED')


def _observed_quota(body, manifest):
    expected = resource_quantities(manifest['spec']['hard'])
    spec, status = body['spec'], body.get('status', {})
    if (not isinstance(spec, dict) or set(spec) - {'hard', 'scopes', 'scopeSelector'}
            or spec.get('scopes', []) != [] or spec.get('scopeSelector') is not None
            or resource_quantities(spec.get('hard')) != expected or resource_quantities(status.get('hard')) != expected
            or resource_quantities(status.get('used')) != dict.fromkeys(expected, 0)):
        raise ClusterTransportError('QUOTA_NOT_OBSERVED', 'READ_FAILED')


def inspect_prerequisites(reader, plan, owned, runtime_class):
    """Compare exact planned guards and an approved RuntimeClass without mutating the cluster."""
    plan = validate_plan(plan)
    approved = RuntimeClassExpectation.model_validate(runtime_class.model_dump())
    resources = tuple(OwnedResource.model_validate(item.model_dump()) for item in owned)
    if tuple(resource.kind for resource in resources) != PREREQUISITES:
        raise ClusterTransportError('PREREQUISITE_RECEIPTS_REQUIRED', 'NOT_DISPATCHED')
    namespace, account, policy, quota = resources
    rendered = build_sandbox_bundle(plan.profile, plan.attempt)
    manifests = {manifest['kind']: bind_manifest(manifest, plan, None if manifest['kind'] == 'Namespace' else namespace.uid)
                 for manifest in rendered[:4]}
    for item in resources:
        if item.name != manifests[item.kind]['metadata']['name']:
            raise ClusterTransportError('PREREQUISITE_RECEIPT_OUTSIDE_PLAN', 'NOT_DISPATCHED')
    ns = f'/api/v1/namespaces/{namespace.name}'
    policy_path = f'/apis/networking.k8s.io/v1/namespaces/{namespace.name}/networkpolicies/{policy.name}'
    try:
        initial = reader.get(ns)
        namespace_version = _identity(initial, manifests['Namespace'], namespace)
        if initial.get('status', {}).get('phase') != 'Active':
            raise ClusterTransportError('NAMESPACE_NOT_ACTIVE', 'READ_FAILED')
        before = _observed_runtime(reader.runtime_class(), plan.profile, approved)
        service_account = reader.get(f'{ns}/serviceaccounts/{account.name}')
        _identity(service_account, manifests['ServiceAccount'], account)
        if (service_account.get('automountServiceAccountToken') is not False
                or service_account.get('secrets', []) != [] or service_account.get('imagePullSecrets', []) != []):
            raise ClusterTransportError('SERVICE_ACCOUNT_NOT_TOKEN_FREE', 'READ_FAILED')
        network = reader.get(policy_path)
        policy_version = _identity(network, manifests['NetworkPolicy'], policy)
        if not _network_policy(network):
            raise ClusterTransportError('NETWORK_POLICY_NOT_DENY_ALL', 'READ_FAILED')
        _observed_policy_list(reader.network_policies(), policy, namespace.name, policy_version)
        quota_body = reader.get(f'{ns}/resourcequotas/{quota.name}')
        _identity(quota_body, manifests['ResourceQuota'], quota)
        _observed_quota(quota_body, manifests['ResourceQuota'])
        if reader.get(f'/apis/batch/v1/namespaces/{namespace.name}/jobs/agent') is not None:
            raise ClusterTransportError('UNEXPECTED_AGENT_JOB', 'READ_FAILED')
        if (_observed_runtime(reader.runtime_class(), plan.profile, approved) != before
                or _identity(reader.get(ns), manifests['Namespace'], namespace) != namespace_version):
            raise ClusterTransportError('CLUSTER_PREREQUISITES_CHANGED', 'READ_FAILED')
    except ClusterTransportError as error:
        # Create receipt validation is reused for identity, never for read-side adoption.
        raise ClusterTransportError(error.code, 'READ_FAILED') from None
    except Exception:
        raise ClusterTransportError('PREREQUISITE_READ_FAILED', 'READ_FAILED') from None

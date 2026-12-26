"""Pure wire-contract cases, not simulated Kubernetes execution/acceptance."""
import copy

import pytest
from pydantic import ValidationError

from governance.sandbox_manifests import build_sandbox_bundle
from runner.kubernetes_protocol import (
    ClusterConnection, ClusterTransportError, DeleteAcknowledgement, MAX_RESPONSE_BYTES,
    decode_object, delete_acknowledgement, mutation_failure_outcome, not_found, resource_receipt,
)
from runner.models import OwnedResource
from poc.tests.test_runner_postgres import plan


@pytest.mark.parametrize('server', [
    'http://cluster.internal', 'https://user:password@cluster.internal',
    'https://cluster.internal/api', 'https://cluster.internal?token=secret',
    'https://cluster.internal#fragment', 'https://cluster.internal:0',
    'https://cluster.internal:65536', ' https://cluster.internal',
])
def test_only_explicit_root_https_authorities_are_accepted(server):
    with pytest.raises(ValidationError):
        ClusterConnection(server=server, ca_pem='test certificate text')


@pytest.mark.parametrize('body', [b'[]', b'{"uid":"a","uid":"b"}', b'{"number":NaN}',
    b'\xff', b'{' + b' ' * MAX_RESPONSE_BYTES + b'}'],
    ids=['non-object', 'duplicate-key', 'non-finite', 'invalid-utf8', 'oversized'])
def test_ambiguous_or_oversized_json_is_sanitized(body):
    with pytest.raises(ClusterTransportError) as failure:
        decode_object(body)
    assert str(failure.value) == 'INVALID_CLUSTER_JSON:UNKNOWN'


def test_not_found_requires_a_kubernetes_failure_status_not_a_proxy_page():
    assert not not_found({}, 404)
    assert not not_found({'kind': 'Status', 'code': 404}, 404)
    assert not_found(dict(apiVersion='v1', kind='Status', status='Failure',
                          code=404, reason='NotFound'), 404)


@pytest.mark.parametrize('status,reason,expected', [
    (409, 'AlreadyExists', 'REJECTED'), (403, 'Forbidden', 'REJECTED'),
    (422, 'Invalid', 'REJECTED'), (408, 'Timeout', 'UNKNOWN'),
    (429, 'TooManyRequests', 'UNKNOWN'), (504, 'Timeout', 'UNKNOWN'),
    (409, 'UnknownProxyReason', 'UNKNOWN'), (400, 'InternalError', 'UNKNOWN'),
])
def test_mutation_rejection_requires_a_recognized_status_reason_pair(status, reason, expected):
    body = dict(apiVersion='v1', kind='Status', status='Failure', code=status, reason=reason)
    assert mutation_failure_outcome(body, status) == expected
    body['code'] = str(status)
    assert mutation_failure_outcome(body, status) == 'UNKNOWN'


@pytest.mark.parametrize('reason', [None, [], {}, 403, True])
def test_malformed_failure_reasons_keep_ambiguity(reason):
    body = dict(apiVersion='v1', kind='Status', status='Failure', code=403, reason=reason)
    assert mutation_failure_outcome(body, 403) == 'UNKNOWN'


def test_uid_receipt_contract_retains_identity_on_metadata_drift():
    definition = plan()
    manifest = build_sandbox_bundle(definition.profile, definition.attempt)[0]
    body = copy.deepcopy(manifest)
    body['metadata']['uid'] = 'contract-test-uid'
    resource = resource_receipt(body, manifest)
    assert resource.kind == 'Namespace' and resource.uid == 'contract-test-uid'
    body['metadata']['labels']['platform.ai/attempt'] = 'changed'
    with pytest.raises(ClusterTransportError) as failure:
        resource_receipt(body, manifest)
    assert failure.value.outcome == 'UNKNOWN' and failure.value.resource == resource


def test_delete_acknowledgement_cannot_assert_termination():
    resource = OwnedResource(kind='Job', name='agent', uid='contract-test-uid')
    with pytest.raises(ValidationError):
        DeleteAcknowledgement(resource=resource, status='ACKNOWLEDGED', termination_verified=True)
    assert DeleteAcknowledgement(resource=resource, status='ABSENT').termination_verified is False


def test_delete_failure_or_missing_uid_cannot_be_converted_to_success():
    resource = OwnedResource(kind='Job', name='agent', uid='contract-test-uid')
    definition = plan()
    manifest = build_sandbox_bundle(definition.profile, definition.attempt)[-1]
    for body in ({'apiVersion': 'v1', 'kind': 'Status', 'status': 'Failure',
                  'details': {'uid': resource.uid}},
                 {'apiVersion': 'v1', 'kind': 'Status', 'status': 'Success', 'details': {}}):
        with pytest.raises(ClusterTransportError):
            delete_acknowledgement(body, resource, manifest)

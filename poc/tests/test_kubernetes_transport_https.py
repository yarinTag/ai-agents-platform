"""Real local HTTPS rejection contracts; no mocked client or cluster success."""
import hashlib
import json
import os
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization

from runner import kubernetes_transport
from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError, bind_manifest
from runner.kubernetes_transport import KubernetesTransport
from runner.models import OwnedResource
from runner.readiness import connection_sha256
from poc.tests.kubernetes_https_support import authority_certificate, tls_error_server
from poc.tests.test_runner_postgres import plan


def deny_mutation(*_):
    raise AssertionError('TLS read tests must not issue mutations.')


@pytest.mark.parametrize('remaining,elapsed,code', [
    (10.5, 1, 'CREATE_NOT_ACKNOWLEDGED'),
    (10.5, 2, 'JOB_LIFETIME_REQUIRES_REPLAN'),
    (10.5, 15, 'ATTEMPT_LIFETIME_EXPIRED'),
    (0.5, 0, 'JOB_LIFETIME_REQUIRES_REPLAN'),
], ids=['fits', 'stale-duration', 'expired', 'less-than-a-second'])
def test_job_lifetime_bounds_authorized_dispatch(tls_error_server, monkeypatch, remaining, elapsed, code):
    server, ca_pem = tls_error_server
    definition = plan()
    connection = ClusterConnection(server=server.endpoint, ca_pem=ca_pem)
    wall_time = definition.deadline_at - remaining
    monkeypatch.setattr(kubernetes_transport, 'time',
                        SimpleNamespace(time=lambda: wall_time, monotonic=time.monotonic))
    approved = []

    def authorize(plan_hash, action, kind, digest, namespace_uid, *, cluster_connection_sha256):
        nonlocal wall_time
        assert (plan_hash, action, kind, namespace_uid) == (definition.fingerprint(), 'create', 'Job', 'fixture-ns')
        assert cluster_connection_sha256 == connection_sha256(connection)
        approved.append(digest)
        wall_time += elapsed
        return True

    with KubernetesTransport(definition, connection,
                             lambda: 'isolated-test-token', authorize) as transport:
        namespace = OwnedResource(kind='Namespace', name=transport.namespace, uid='fixture-ns')
        server.read_document = bind_manifest(transport.manifests['Namespace'], definition)
        server.read_document['metadata']['uid'] = namespace.uid
        with pytest.raises(ClusterTransportError, match=code) as failure:
            transport.create('Job', namespace_receipt=namespace)
    assert len(approved) == int(remaining >= 1)
    if elapsed == 1:
        assert server.mutations == ['POST']
        assert [hashlib.sha256(body).hexdigest() for body in server.mutation_bodies] == approved
        assert json.loads(server.mutation_bodies[0])['spec']['activeDeadlineSeconds'] == 9
    else:
        assert failure.value.outcome == 'NOT_DISPATCHED'
        assert server.mutations == []


def test_redirect_is_not_followed_and_provider_body_is_not_exposed(tls_error_server):
    server, ca_pem = tls_error_server
    server.response_status = 302
    with KubernetesTransport(plan(), ClusterConnection(server=server.endpoint, ca_pem=ca_pem),
                             lambda: 'isolated-test-token', deny_mutation) as transport:
        with pytest.raises(ClusterTransportError) as failure:
            transport.get(transport.paths['Namespace'])
    assert len(server.observed) == 1
    assert 'private-provider-body' not in str(failure.value)
    assert 'isolated-test-token' not in str(failure.value)


def test_untrusted_tls_fails_before_http_authorization_is_sent(tls_error_server):
    server, _ = tls_error_server
    _, another_ca = authority_certificate()
    ca_pem = another_ca.public_bytes(serialization.Encoding.PEM).decode()
    with KubernetesTransport(plan(), ClusterConnection(server=server.endpoint, ca_pem=ca_pem),
                             lambda: 'isolated-test-token', deny_mutation) as transport:
        with pytest.raises(ClusterTransportError):
            transport.get(transport.paths['Namespace'])
    assert server.observed == []


def test_plan_path_validation_happens_without_contacting_server(tls_error_server):
    server, ca_pem = tls_error_server
    with KubernetesTransport(plan(), ClusterConnection(server=server.endpoint, ca_pem=ca_pem),
                             lambda: 'isolated-test-token', deny_mutation) as transport:
        for path in ('https://elsewhere.invalid/api', '/api/v1/secrets',
                     transport.paths['Namespace'] + '?watch=true'):
            with pytest.raises(ClusterTransportError, match='PATH_OUTSIDE_PLAN'):
                transport.get(path)
    assert server.observed == []


def test_environment_proxy_is_ignored_and_host_token_is_reloaded(tls_error_server):
    server, ca_pem = tls_error_server
    original = {key: os.environ.get(key) for key in ('HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY')}
    count = 0

    def token():
        nonlocal count
        count += 1
        return 'rotating-test-token-' + str(count)

    try:
        os.environ.update(HTTPS_PROXY='http://127.0.0.1:1', ALL_PROXY='http://127.0.0.1:1', NO_PROXY='')
        with KubernetesTransport(plan(), ClusterConnection(server=server.endpoint, ca_pem=ca_pem),
                                 token, deny_mutation) as transport:
            for _ in range(2):
                with pytest.raises(ClusterTransportError):
                    transport.get(transport.paths['Namespace'])
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    assert [entry[1] for entry in server.observed] == [
        'Bearer rotating-test-token-1', 'Bearer rotating-test-token-2']


@pytest.mark.parametrize('method', ['create', 'delete'])
@pytest.mark.parametrize('status,reason,outcome', [
    (408, 'Timeout', 'UNKNOWN'), (429, 'TooManyRequests', 'UNKNOWN'),
    (503, 'ServiceUnavailable', 'UNKNOWN'), (409, 'UnknownProxyReason', 'UNKNOWN'),
    (409, 'AlreadyExists', 'REJECTED'), (403, 'Forbidden', 'REJECTED'),
])
def test_mutation_errors_keep_ambiguity_without_automatic_retry(
        tls_error_server, method, status, reason, outcome):
    server, ca_pem = tls_error_server
    server.response_status, server.response_reason = status, reason
    with KubernetesTransport(plan(), ClusterConnection(server=server.endpoint, ca_pem=ca_pem),
                             lambda: 'isolated-test-token', lambda *_: True) as transport:
        with pytest.raises(ClusterTransportError) as failure:
            if method == 'create':
                transport.create('Namespace')
            else:
                transport.delete(OwnedResource(kind='Namespace', name=transport.namespace,
                                               uid='isolated-test-uid'))
    assert failure.value.outcome == outcome
    assert failure.value.resource is None
    assert server.mutations == ['POST' if method == 'create' else 'DELETE']
    assert len(server.observed) == 1


def test_denied_current_mutation_authority_sends_no_http_request(tls_error_server):
    server, ca_pem = tls_error_server
    with KubernetesTransport(plan(), ClusterConnection(server=server.endpoint, ca_pem=ca_pem),
                             lambda: 'isolated-test-token', lambda *_: False) as transport:
        with pytest.raises(ClusterTransportError, match='CURRENT_MUTATION_AUTHORITY_DENIED'):
            transport.create('Namespace')
    assert server.observed == [] and server.mutations == []

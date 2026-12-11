"""Real local HTTPS rejection contracts; no mocked client or cluster success."""
import os
import time

import pytest
from cryptography.hazmat.primitives import serialization

from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError
from runner.kubernetes_transport import KubernetesTransport
from runner.models import OwnedResource
from runner.readiness import connection_sha256
from poc.tests.kubernetes_https_support import authority_certificate, tls_error_server
from poc.tests.test_runner_postgres import plan


def deny_mutation(*_):
    raise AssertionError('TLS read tests must not issue mutations.')


def test_job_lifetime_does_not_replan_after_authorization_crosses_second(tls_error_server):
    server, ca_pem = tls_error_server
    connection = ClusterConnection(server=server.endpoint, ca_pem=ca_pem)

    def authorize(*_, cluster_connection_sha256):
        assert cluster_connection_sha256 == connection_sha256(connection)
        time.sleep(1.1)
        return True
    with KubernetesTransport(plan(), connection,
                             lambda: 'isolated-test-token', authorize) as transport:
        manifest = transport.manifests['Job']
        time.sleep(1 - time.time() % 1 + 0.05)
        manifest['spec']['activeDeadlineSeconds'] = transport.plan.deadline_at - int(time.time())
        status, _ = transport._request('POST', transport.collections['Job'], payload=manifest, kind='Job')
        assert status == server.response_status
    assert server.mutations == ['POST']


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

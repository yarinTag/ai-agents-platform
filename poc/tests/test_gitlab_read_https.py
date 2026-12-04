"""Unexecuted real loopback TLS rejection cases, never successful GitLab emulation."""
import pytest
from cryptography.hazmat.primitives import serialization

from integrations.gitlab_read import GitLabReadClient
from integrations.gitlab_read_contracts import GitLabConnection, GitLabReadError
from poc.tests.kubernetes_https_support import authority_certificate, tls_error_server
from poc.tests.test_runner_postgres import plan


@pytest.mark.parametrize('status', [302, 401, 403, 404, 429, 503])
def test_exact_project_read_errors_do_not_redirect_retry_or_expose_token(tls_error_server, status):
    server, ca_pem = tls_error_server
    server.response_status = status
    with GitLabReadClient(plan(), GitLabConnection(server=server.endpoint, ca_pem=ca_pem),
                         'test-connector', 7, lambda: 'isolated-private-token', lambda *_: True) as client:
        with pytest.raises(GitLabReadError) as failure:
            client.project()
    assert server.observed == [('/api/v4/projects/7', None)]
    assert server.mutations == []
    assert 'isolated-private-token' not in str(failure.value)
    assert 'private-provider-body' not in str(failure.value)


def test_current_policy_denial_prevents_http(tls_error_server):
    server, ca_pem = tls_error_server
    with GitLabReadClient(plan(), GitLabConnection(server=server.endpoint, ca_pem=ca_pem),
                         'test-connector', 7, lambda: 'isolated-token', lambda *_: False) as client:
        with pytest.raises(GitLabReadError, match='CURRENT_GITLAB_AUTHORITY_DENIED'):
            client.project()
    assert server.observed == []


def test_bad_ref_cannot_contact_server_or_expand_project_scope(tls_error_server):
    server, ca_pem = tls_error_server
    with GitLabReadClient(plan(), GitLabConnection(server=server.endpoint, ca_pem=ca_pem),
                         'test-connector', 7, lambda: 'isolated-token', lambda *_: True) as client:
        with pytest.raises(GitLabReadError):
            client.resolve_ref('../projects/8')
    assert server.observed == []


def test_ref_slashes_are_encoded_as_a_single_api_parameter(tls_error_server):
    server, ca_pem = tls_error_server
    with GitLabReadClient(plan(), GitLabConnection(server=server.endpoint, ca_pem=ca_pem),
                         'test-connector', 7, lambda: 'isolated-token', lambda *_: True) as client:
        with pytest.raises(GitLabReadError):
            client.resolve_ref('feature/topic')
    assert server.observed == [('/api/v4/projects/7/repository/commits/feature%2Ftopic', None)]


def test_wrong_ca_rejects_before_sending_http_credentials(tls_error_server):
    server, _ = tls_error_server
    _, wrong_ca = authority_certificate()
    ca_pem = wrong_ca.public_bytes(serialization.Encoding.PEM).decode()
    with GitLabReadClient(plan(), GitLabConnection(server=server.endpoint, ca_pem=ca_pem),
                         'test-connector', 7, lambda: 'isolated-token', lambda *_: True) as client:
        with pytest.raises(GitLabReadError):
            client.project()
    assert server.observed == []


@pytest.mark.parametrize('operation,subject,path', [
    ('repository_tree', 'a' * 40 + ':1', '/api/v4/projects/7/repository/tree?ref=' + 'a' * 40 + '&recursive=true&per_page=100&page=1'),
    ('read_blob', 'a' * 40 + ':' + 'b' * 40, '/api/v4/projects/7/repository/blobs/' + 'b' * 40 + '/raw'),
])
def test_pinned_content_paths_fail_once_against_real_tls_error_server(
        tls_error_server, operation, subject, path):
    server, ca_pem = tls_error_server
    with GitLabReadClient(plan(), GitLabConnection(server=server.endpoint, ca_pem=ca_pem),
                         'test-connector', 7, lambda: 'isolated-token', lambda *_: True) as client:
        with pytest.raises(GitLabReadError):
            client._read(operation, subject)
    assert server.observed == [(path, None)] and server.mutations == []

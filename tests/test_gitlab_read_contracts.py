"""Pure contract decoding, not simulated successful GitLab operations."""
import pytest
from pydantic import ValidationError

from integrations.gitlab_read_contracts import (
    GitLabConnection, GitLabReadError, commit_projection, decode_json, project_projection, validate_ref,
)


@pytest.mark.parametrize('server', ['http://gitlab.internal', 'https://user:secret@gitlab.internal',
    'https://gitlab.internal/api', 'https://gitlab.internal?token=secret', 'https://gitlab.internal:0'])
def test_connection_requires_explicit_root_https_without_credentials(server):
    with pytest.raises(ValidationError):
        GitLabConnection(server=server, ca_pem='test-only')


@pytest.mark.parametrize('ref', ['..', '../other', 'feature/../../secret', '/main', 'main?sudo=user',
    'main#fragment', 'https://elsewhere.invalid', 'main.lock', 'a//b', 'a/.hidden', 'a b', 'main\n'])
def test_untrusted_refs_cannot_change_http_route(ref):
    with pytest.raises(GitLabReadError):
        validate_ref(ref)


def test_projection_uses_stable_numeric_project_and_omits_provider_urls():
    assert project_projection(dict(id=7, path_with_namespace='group/repo', default_branch='main',
        http_url_to_repo='https://credential@elsewhere.invalid/repo'), 7) == dict(
            project_id=7, path_with_namespace='group/repo', default_branch='main')
    with pytest.raises(GitLabReadError):
        project_projection(dict(id=8, path_with_namespace='group/repo'), 7)
    with pytest.raises(GitLabReadError):
        project_projection(dict(id=True, path_with_namespace='group/repo'), 1)


def test_commit_projection_requires_full_id_and_exact_pinned_sha():
    assert commit_projection(dict(id='a' * 40), 'feature/topic')['commit_sha'] == 'a' * 40
    with pytest.raises(GitLabReadError):
        commit_projection(dict(id='b' * 40), 'a' * 40)
    with pytest.raises(GitLabReadError):
        commit_projection(dict(id='abcdef'), 'main')


@pytest.mark.parametrize('body', [b'[]', b'{"id":1,"id":2}', b'{"number":NaN}', b'\xff'])
def test_ambiguous_json_rejects_without_returning_provider_text(body):
    with pytest.raises(GitLabReadError, match='INVALID_GITLAB_JSON'):
        decode_json(body)

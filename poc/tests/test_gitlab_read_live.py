"""Manual-only reads against an explicitly authorized real isolated GitLab project."""
import os
from pathlib import Path

import pytest

from integrations.gitlab_read import GitLabReadClient
from integrations.gitlab_read_contracts import GitLabConnection
from poc.tests.test_runner_postgres import plan


def test_real_project_ref_and_pinned_commit_identity():
    if os.environ.get('GITLAB_TEST_READS') != 'isolated-project-only':
        pytest.skip('Explicit isolated GitLab project read authorization required.')
    names = ('GITLAB_TEST_SERVER', 'GITLAB_TEST_CA_FILE', 'GITLAB_TEST_TOKEN_FILE',
             'GITLAB_TEST_PROJECT_ID', 'GITLAB_TEST_REF')
    if any(not os.environ.get(name) for name in names):
        pytest.fail('Explicit GitLab test server/CA/token-file/project/ref required.')
    project_id = int(os.environ['GITLAB_TEST_PROJECT_ID'])
    definition = plan(org='isolated-gitlab-test')
    connection = GitLabConnection(server=os.environ['GITLAB_TEST_SERVER'],
        ca_pem=Path(os.environ['GITLAB_TEST_CA_FILE']).read_text())
    token_path = Path(os.environ['GITLAB_TEST_TOKEN_FILE'])
    snapshot_enabled = os.environ.get('GITLAB_TEST_SNAPSHOT') == 'bounded-read-only'

    def current(scope, operation, subject):
        # Operator test scope only, not a production grant or database adapter.
        return (scope.plan_sha256 == definition.fingerprint() and
                scope.project_id == project_id and scope.origin == connection.server and
                (operation in {'project_metadata', 'resolve_ref'} or snapshot_enabled and
                 operation in {'repository_snapshot', 'repository_tree', 'read_blob'}))

    with GitLabReadClient(definition, connection, 'isolated-test-connector', project_id,
                         lambda: token_path.read_text().strip(), current) as client:
        project = client.project()
        assert project['project_id'] == project_id
        resolved = client.resolve_ref(os.environ['GITLAB_TEST_REF'])
        pinned = client.resolve_ref(resolved['commit_sha'])
        assert pinned['commit_sha'] == resolved['commit_sha']
        assert pinned['project_id'] == project_id
        if snapshot_enabled:
            snapshot = client.snapshot(pinned['commit_sha'])
            assert snapshot.commit_sha == pinned['commit_sha']
            assert snapshot.scope.project_id == project_id
            assert snapshot.opaque_bytes()

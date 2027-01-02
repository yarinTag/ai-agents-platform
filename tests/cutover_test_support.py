"""Real one-organization SQLite source and disposable v4 PostgreSQL fixture."""
from contextlib import closing
import sqlite3

import pytest

from storage.operational_snapshot import extract_operational_history
from storage.postgres_cutover_decisions import PostgresCutoverDecisions
from tests.test_configuration_migration import source
from tests.test_execution_migration import history_source
from tests.test_agent_migration import agent_source
from tests.operational_migration_support import operational_source
from tests.test_operational_migration import operational_migration
from tests.test_runner_postgres import journal


@pytest.fixture
def single_org_source(operational_source):
    with closing(sqlite3.connect(operational_source)) as connection, connection:
        connection.execute('PRAGMA foreign_keys=ON')
        connection.execute("DELETE FROM workflow_revisions WHERE workflow_id='wf-org-b'")
        connection.execute("DELETE FROM workflows WHERE organization_id='org-b'")
        connection.execute("DELETE FROM departments WHERE organization_id='org-b'")
        connection.execute("DELETE FROM users WHERE organization_id='org-b'")
        connection.execute("DELETE FROM organizations WHERE id='org-b'")
    return operational_source


@pytest.fixture
def domain_source(single_org_source):
    from storage import agent_domains as domains
    with closing(sqlite3.connect(single_org_source)) as conn, conn:
        conn.row_factory = sqlite3.Row
        scope = dict(org_id='org-a', dept_id='dept-org-a')
        domain = domains.create_domain(conn, **scope, agent_id='agent-a', actor_id='user-org-a',
                                       project_id='project-a', name='Archived notes')
        scope['domain_id'] = domain['domain_id']
        lease = domains.claim_writer(conn, **scope, attempt_id='first')
        domains.promote(conn, **scope, expected_base_version=0, attempt_id='first',
                        attempt_epoch=lease['attempt_epoch'], actor_id='user-org-a',
                        artifact_manifest=[{'artifact_id': 'notes', 'sha256': 'a' * 64}])
        domains.quarantine_version(conn, **scope, version=1, reason='review', actor_id='user-org-a')
    return single_org_source


@pytest.fixture
def decisions(single_org_source, operational_migration):
    snapshot = extract_operational_history(single_org_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    journal = PostgresCutoverDecisions(operational_migration.connect, operational_migration.namespace)
    journal.initialize('org-a', 'user-org-a')
    return journal


def archived_publication(path):
    """Create an independently completed GitLab step through the real SQLite journal."""
    from contextlib import contextmanager
    from types import SimpleNamespace
    import hashlib
    from storage import workspace_effects as effects

    @contextmanager
    def connection():
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            yield conn

    with connection() as conn:
        conn.execute("""INSERT INTO task_runs (run_id,agent_id,prompt,status,created_at,organization_id)
            VALUES ('task-pub','agent-a','Fixture','COMPLETED','2026-11-20','org-a')""")
        conn.execute("""INSERT INTO workflow_executions (id,workflow_id,trigger_type,status,department_id)
            VALUES ('exec-pub','wf-org-a','MANUAL','RUNNING','dept-org-a')""")
        conn.execute("""INSERT INTO workflow_step_runs (id,execution_id,step_key,agent_id,status,task_run_id)
            VALUES ('step-pub','exec-pub','publish','agent-a','RUNNING','task-pub')""")
    db = SimpleNamespace(_get_connection=connection)
    step = SimpleNamespace(agent_id='agent-a',key='publish',params={})
    workspace = dict(task_id='task-pub',execution_id='exec-pub',connector_id='connector-a',
                     repository='group/repo',base_branch='main',commit='a'*40,
                     provider='gitlab',project_id=17,source_sha256='1'*64)
    patch = b'diff --git a/private b/private\n+private publication evidence\r\n'
    operation = effects.start_push(db,workspace,step,'work','b'*40,hashlib.sha256(patch).hexdigest(),patch=patch)
    effects.confirm_push(db,operation)
    effects.start_draft(db,operation,step)
    effects.confirm_draft(db,operation,dict(iid=12,source_project_id=17,target_project_id=17,project_id=17,
        web_url='https://git.example.invalid/group/repo/-/merge_requests/12',
        source_branch='work',target_branch='main',sha='b'*40,state='opened',draft=True,
        diff_refs=dict(head_sha='b'*40,start_sha='a'*40,base_sha='a'*40)))
    with connection() as conn:
        conn.execute("UPDATE workflow_step_runs SET status='COMPLETED' WHERE id='step-pub'")
        conn.execute("UPDATE workflow_executions SET status='COMPLETED' WHERE id='exec-pub'")
    return operation,patch

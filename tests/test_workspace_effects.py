"""Durable publication transitions with real workflow scope and SQLite connections."""
import hashlib
import pytest
from storage import workspace_effects as effects
from runtime.models import TaskStatus
from test_workflow_agent_domains import bound, admit, complete, setup


@pytest.fixture
def publication(bound):
    db, _, domain, step = bound
    task, record = admit(db, domain)
    task.status = TaskStatus.COMPLETED
    task.result = 'private text'
    db.save_task_run(task)
    workspace = dict(task_id=task.run_id, execution_id=record['execution_id'], connector_id='git',
                     repository='org/repo', base_branch='main', commit='a' * 40)
    return db, step, task, record, workspace


def start(publication):
    db, step, _, _, workspace = publication
    patch = b'diff --git a/example b/example\n+private text\r\n'
    return effects.start_push(db, workspace, step, 'work', 'b' * 40,hashlib.sha256(patch).hexdigest(),patch=patch)


def expire(db):
    with db._get_connection() as conn:
        conn.execute("UPDATE agent_domains SET lease_expires_at='2000-01-01' WHERE agent_id='chat-agent'")


def read(publication):
    db, step, task, record, _ = publication
    with db._get_connection() as conn:
        return effects.evidence(conn, record['execution_id'], task.run_id, step.key)


def response():
    return dict(number=19, draft=True, state='open', html_url='https://github.com/org/repo/pull/19',
                head=dict(sha='b' * 40, ref='work', repo=dict(full_name='org/repo')),
                base=dict(sha='a' * 40, ref='main', repo=dict(full_name='org/repo')))


@pytest.mark.parametrize('phase', ['push', 'draft'])
def test_epoch_before_new_dispatch(publication, phase):
    db, step, *_ = publication
    if phase == 'draft':
        operation = start(publication)
        effects.confirm_push(db, operation)
    expire(db)
    with pytest.raises(ValueError, match='writer'):
        start(publication) if phase == 'push' else effects.start_draft(db, operation, step)
    assert read(publication) is None if phase == 'push' else read(publication)['draft'] == 'NOT_SENT'


def test_lost_responses_fence_resubmission(publication):
    db, step, *_ = publication
    operation = start(publication)
    assert read(publication)['push'] == 'UNKNOWN'
    with pytest.raises(ValueError, match='reserved'):
        start(publication)
    effects.confirm_push(db, operation)
    effects.start_draft(db, operation, step)
    with pytest.raises(ValueError, match='reconciled'):
        effects.start_draft(db, operation, step)
    for key in ('head', 'base', 'number', 'draft', 'state', 'html_url'):
        payload = response()
        if key in ('head', 'base'):
            payload[key]['sha'] = 'd' * 40
        else:
            payload.pop(key)
        with pytest.raises(ValueError, match='Unverified'):
            effects.confirm_draft(db, operation, payload)
    assert read(publication)['draft'] == 'UNKNOWN'


def test_archive_binds_draft_to_original_writer(publication):
    from storage.domain_history_archive import capture
    from storage.configuration_snapshot import MigrationConflict
    db, step, task, record, _ = publication
    operation = start(publication)
    effects.confirm_push(db, operation)
    effects.start_draft(db, operation, step)
    complete(db, task, record)
    with db._get_connection() as conn:
        conn.execute("""INSERT INTO mcp_connectors (id,name,provider,organization_id)
                        VALUES ('git','Archive test','github','org-chat')""")
        with pytest.raises(MigrationConflict, match='requires reconciliation'):
            capture(conn, 'org-chat')
    effects.confirm_draft(db, operation, response())
    with db._get_connection() as conn:
        assert capture(conn, 'org-chat')['workspace_effects'][0]['operation_id'] == operation
        conn.execute("UPDATE workspace_effects SET receipt='{}'")
        with pytest.raises(MigrationConflict, match='receipt mismatch'):
            capture(conn, 'org-chat')


def test_late_verified_receipt_survives_promotion_failure(publication):
    db, step, task, record, _ = publication
    operation = start(publication)
    effects.confirm_push(db, operation)
    effects.start_draft(db, operation, step)
    expire(db)
    effects.confirm_draft(db, operation, response())
    complete(db, task, record)
    assert record['status'] == 'COMPLETED' and 'promotion blocked' in record['error_message']
    assert read(publication)['receipt']['number'] == 19
    with db._get_connection() as conn:
        assert conn.execute('SELECT state FROM workflow_domain_attempts WHERE task_id=?',
                            (task.run_id,)).fetchone()[0] == 'PUBLISHED_PROMOTION_BLOCKED'
        assert effects.evidence(conn, 'another-execution', task.run_id, step.key) is None
        assert effects.read_patch(conn,record['execution_id'],task.run_id,step.key,operation).endswith(b'private text\r\n')


def test_patch_integrity_before_dispatch_and_archival(publication):
    from storage.domain_history_archive import capture
    from storage.configuration_snapshot import MigrationConflict
    db,step,task,record,workspace = publication
    with pytest.raises(ValueError,match='bounded'):
        effects.start_push(db,workspace,step,'work','b'*40,'a'*64,patch=b'mismatch')
    assert read(publication) is None
    operation = start(publication)
    assert 'private text' not in str(read(publication))
    effects.confirm_push(db,operation)
    with db._get_connection() as conn:
        with pytest.raises(ValueError):
            effects.read_patch(conn,'other',task.run_id,step.key,operation)
        conn.execute("UPDATE workspace_patches SET payload='YWJj'")
        conn.execute("""INSERT INTO mcp_connectors (id,name,provider,organization_id)
                        VALUES ('git','Archive test','github','org-chat')""")
    with pytest.raises(ValueError,match='integrity'):
        effects.start_draft(db,operation,step)
    assert read(publication)['draft']=='NOT_SENT'
    complete(db,task,record)
    with db._get_connection() as conn,pytest.raises(MigrationConflict,match='publication patch'):
        capture(conn,'org-chat')


def test_binary_patch_roundtrip(tmp_path):
    import subprocess
    from integrations.repo_workspace import _publication_patch
    root = tmp_path/'repo'
    root.mkdir()

    def git(*args,data=None):
        return subprocess.run(['git','-C',str(root),'-c','core.autocrlf=false','-c','user.name=Fixture',
            '-c','user.email=fixture@example.invalid','-c','commit.gpgSign=false',*args],
            input=data,capture_output=True,check=True).stdout.strip().decode()

    git('init','--template=')
    (root/'sample.txt').write_bytes(b'old\r\n')
    git('add','.')
    git('commit','-m','base')
    base = git('rev-parse','HEAD')
    (root/'sample.txt').write_bytes(b'new\r\n')
    (root/'example.bin').write_bytes(bytes(range(256)))
    git('add','.')
    git('commit','-m','change')
    head = git('rev-parse','HEAD')
    patch = _publication_patch(dict(worktree=root,gitdir=root/'.git',commit=base),head)
    assert b'GIT binary patch' in patch and b'+new\r\n' in patch
    git('read-tree',base)
    git('apply','--cached','--binary','-',data=patch)
    assert git('write-tree')==git('rev-parse','HEAD^{tree}')


def test_gitlab_draft_requires_exact_project_and_refs(publication):
    from storage.domain_history_archive import capture
    db, step, task, record, workspace = publication
    workspace.update(provider='gitlab',project_id=17,source_sha256='a'*64)
    operation = start(publication)
    effects.confirm_push(db,operation)
    effects.start_draft(db,operation,step)
    refs = dict(head_sha='b'*40,start_sha='a'*40,base_sha='a'*40)
    mr = dict(iid=12,source_project_id=17,target_project_id=17,project_id=17,
              web_url='https://git.example.invalid/org/repo/-/merge_requests/12',
              source_branch='work',target_branch='main',sha='b'*40,state='opened',draft=True,diff_refs=refs)
    for key in mr:
        with pytest.raises(ValueError,match='Unverified'):
            effects.confirm_draft(db,operation,dict(mr,**{key:None}))
    for key in refs:
        with pytest.raises(ValueError,match='Unverified'):
            effects.confirm_draft(db,operation,dict(mr,diff_refs=dict(refs,**{key:'d'*40})))
    assert read(publication)['draft']=='UNKNOWN'
    result = dict(changed=True,branch='work',commit='b'*40,pull_request_url=mr['web_url'],
                  operation_id=operation,provider='gitlab',pull_request_number=12)
    scope = db,workspace['execution_id'],task.run_id,step.key
    with pytest.raises(RuntimeError):
        effects.require_confirmed_draft(*scope,result)
    result['pull_request'] = effects.confirm_draft(db,operation,mr)
    effects.require_confirmed_draft(*scope,result)
    for key in result:
        with pytest.raises(RuntimeError):
            effects.require_confirmed_draft(*scope,dict(result,**{key:None}))
    with pytest.raises(RuntimeError):
        effects.require_confirmed_draft(*scope,dict(result,pull_request_url='https://other.invalid'))
    complete(db,task,record)
    with db._get_connection() as conn:
        conn.execute("""INSERT INTO mcp_connectors (id,name,provider,organization_id)
                        VALUES ('git','Archive test','gitlab','org-chat')""")
        archive = capture(conn,'org-chat')
        assert archive['workspace_effects'][0]['operation_id']==operation
        assert archive['workspace_patches'][0]['operation_id']==operation

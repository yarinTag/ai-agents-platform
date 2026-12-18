"""Workflow clone contracts, durable receipts and read-only consumer admission."""
import json

import pytest

from integrations.git_clone_step import _select_tree, select_files
from integrations.git_submodules import attach_submodules
from integrations.repo_cache import _branch_refspecs
from integrations.tool_definitions import ToolAccessError
from poc.tests.test_generic_governance_api import auth, baseline
from workflows.backend_policy import preflight_backends
from workflows.engine import WorkflowEngine
from workflows.git_clone_config import clone_configuration
from workflows.git_clone_runner import read_checkout
from workflows.parser import WorkflowParser
from workflows.sandbox import SandboxManager

OID = 'a' * 40


def _definition(*, consume=False):
    repositories = [
        {'alias': 'app', 'connector_id': 'atlas_github', 'repository': 'owner/repository',
         'ref': 'main', 'depth': 32, 'single_branch': False, 'sparse_paths': ['ci']},
        {'alias': 'library', 'connector_id': 'atlas_github', 'repository': 'owner/other'},
    ]
    steps = [{'key': 'checkout', 'type': 'git.clone', 'agent_id': 'atlas_engineering',
              'params': {'repos': repositories}}]
    if consume:
        steps.append({'key': 'verify', 'type': 'script.run', 'agent_id': 'atlas_engineering',
                      'depends_on': ['checkout'], 'params': {
                          'checkout_sources': {'step': 'checkout', 'repository': 'app'},
                          'script': {'path': 'ci/verify.py', 'interpreter': 'python'},
                      }})
    return {'steps': steps}


def test_git_clone_roundtrip_and_scope():
    definition = WorkflowParser.from_yaml(WorkflowParser.from_dict(_definition()).to_yaml())
    step, = definition.steps
    assert step.type == 'git.clone'
    configuration = clone_configuration(step)
    assert [(repo.alias, repo.depth, repo.single_branch) for repo in configuration.repos] == [
        ('app', 32, False), ('library', 1, True),
    ]
    preflight_backends(definition)
    with pytest.raises(ValueError, match='unavailable in Playground'):
        preflight_backends(definition, playground=True)


@pytest.mark.parametrize('field,value', [
    ('alias', '../app'), ('alias', 'library'), ('alias', 'nul'), ('depth', True), ('depth', 129),
    ('sparse_paths', ['../private']), ('sparse_paths', ['.git/config']), ('submodules', True),
])
def test_git_clone_rejects_invalid_checkout_contract(field, value):
    raw = _definition()
    raw['steps'][0]['params']['repos'][0][field] = value
    with pytest.raises(ValueError):
        WorkflowParser.from_dict(raw)


def test_script_consumer_must_depend_on_its_source():
    raw = _definition(consume=True)
    raw['steps'][1]['depends_on'] = []
    with pytest.raises(ValueError, match='directly dependent'):
        WorkflowParser.from_dict(raw)


def _tree(*entries):
    return ''.join(f'{mode} {kind} {OID} {size}\t{path}\0' for mode, kind, size, path in entries)


def test_git_clone_sparse_paths_select_literal_files_and_reject_symlinks_and_case_aliases():
    files = _tree(('100644', 'blob', 21, 'ci/one.py'), ('100755', 'blob', 21, 'ci/two.sh'),
                  ('120000', 'blob', 10, 'others/link'), ('100644', 'blob', 12, 'cid/untouched'))
    assert select_files(files, ['ci']) == ['ci/one.py', 'ci/two.sh']
    with pytest.raises(ToolAccessError, match='unsupported'):
        select_files(files, [])
    with pytest.raises(ToolAccessError, match='missing'):
        select_files(files, ['ci/missing.py'])
    aliases = _tree(('100644', 'blob', 1, 'Src/a'), ('100644', 'blob', 1, 'src/b'))
    with pytest.raises(ToolAccessError, match='case aliases'):
        select_files(aliases, [])


def test_git_clone_multibranch_fetch_plans_only_advertised_heads():
    def list_refs(argv, env, timeout):
        assert argv == ['git', 'ls-remote', '--heads', '--refs', '--', 'https://github.com/owner/repository.git']
        return f'{OID}\trefs/heads/main\n{OID}\trefs/heads/release/stable\n'

    url = 'https://github.com/owner/repository.git'
    assert _branch_refspecs(list_refs, {}, url, 'refs/heads/main') == [
        '+refs/heads/release/stable:refs/cache/heads/release/stable',
    ]
    with pytest.raises(ToolAccessError, match='32 advertised'):
        _branch_refspecs(lambda *args, **kw: f'{OID}\trefs/heads/main\n' * 33, {}, url, 'refs/heads/main')


def test_git_clone_requires_acyclic_submodule_aliases_and_exact_links():
    raw = _definition()
    parent, child = raw['steps'][0]['params']['repos']
    parent.update(submodules=True, submodule_paths={'vendor/lib': 'library'})
    parent['sparse_paths'] = []
    definition = WorkflowParser.from_dict(raw)
    assert clone_configuration(definition.steps[0]).submodule_parents() == {'library': ('app', 'vendor/lib')}
    tree = _tree(('160000', 'commit', '-', 'vendor/lib'))
    assert _select_tree(tree, [], {'vendor/lib': 'library'}) == ([], {'vendor/lib': OID})
    with pytest.raises(ToolAccessError, match='no declared'):
        select_files(tree, [])
    with pytest.raises(ToolAccessError, match='match the declared'):
        _select_tree(tree, ['elsewhere'], {'vendor/lib': 'library'})
    child.update(submodules=True, submodule_paths={'loop': 'app'})
    with pytest.raises(ValueError, match='cycle'):
        WorkflowParser.from_dict(raw)
    child.update(submodules=False, submodule_paths={}, ref='main')
    with pytest.raises(ValueError, match='ref from the parent'):
        WorkflowParser.from_dict(raw)


def test_submodule_mount_places_children_under_parent_without_top_level_aliases(tmp_path):
    for alias in ('app', 'library', 'nested'):
        (tmp_path / alias).mkdir()
        (tmp_path / alias / f'{alias}.txt').write_text(alias, encoding='utf-8')
    attach_submodules(tmp_path, {'nested': ('library', 'deps/nested'), 'library': ('app', 'vendor/library')})
    assert [path.name for path in tmp_path.iterdir()] == ['app']
    assert (tmp_path / 'app/vendor/library/deps/nested/nested.txt').read_text(encoding='utf-8') == 'nested'


def test_checkout_materializes_selected_files_from_local_git(tmp_path):
    from integrations.git_clone_step import _materialize
    from integrations.repo_workspace import _git_env, _run

    worktree, bare, gitdir = (tmp_path / name for name in ('selected', 'bare', 'private.git'))
    env = _git_env(worktree)
    original = tmp_path / 'original'
    _run(['git', 'init', '--template=', str(original)], env)
    (original / 'ci').mkdir()
    (original / 'ci' / 'check.py').write_text('print("ready")\n', encoding='utf-8')
    (original / 'unused.txt').write_text('not selected', encoding='utf-8')
    (original / '.gitmodules').write_text(
        '[submodule "fixture"]\n\tpath = vendor/lib\n\turl = https://ignored.invalid/lib\n', encoding='utf-8')
    _run(['git', '-C', str(original), 'add', '--all'], env)
    _run(['git', '-C', str(original), 'update-index', '--add', '--cacheinfo', f'160000,{OID},vendor/lib'], env)
    _run(['git', '-C', str(original), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test',
          'commit', '--no-gpg-sign', '-m', 'initial'], env)
    commit = _run(['git', '-C', str(original), 'rev-parse', 'HEAD'], env).strip()
    # Seed from the local fixture. The production fetch path admits fixed HTTPS origins only.
    _run(['git', '-c', 'protocol.file.allow=always', 'clone', '--bare', '--no-hardlinks', '--template=',
          str(original), str(bare)], env)
    links = {}
    _materialize(['ci', 'vendor/lib'], {'vendor/lib': 'library'}, links)(
        bare, worktree, gitdir, commit, 'main', run=_run, env=env)
    assert links == {'vendor/lib': OID}
    assert (worktree / 'ci' / 'check.py').read_text(encoding='utf-8') == 'print("ready")\n'
    assert not (worktree / '.git').exists()
    assert not (worktree / '.gitmodules').exists() and not (worktree / 'vendor/lib').exists()
    assert not (worktree / 'unused.txt').exists()
    assert not (gitdir / 'objects' / 'info' / 'alternates').exists()


def _workflow(baseline, tmp_path):
    db, client = baseline
    connector = db.get_mcp_connector('atlas_github')
    connector.configuration['allowed_repos'].append('owner/other')
    db.save_mcp_connector(connector)
    db.grant_department_mcp_access('atlas_engineering', connector.id, ['clone_repository', 'run_repository_script'])
    workflow = db.create_workflow(id='clone-example', name='Clone example', organization_id='atlas',
                                  department_id='atlas_engineering', definition_json=json.dumps(_definition(consume=True)))
    sandbox = SandboxManager(str(tmp_path / 'sandboxes'))
    sandbox._docker_available = False
    return db, client, workflow, WorkflowEngine(db, sandbox_manager=sandbox)


def test_git_clone_engine_receipt_passes_same_run_pins_to_script(baseline, monkeypatch, tmp_path):
    from workflows import git_clone_runner, script_runner

    db, client, workflow, engine = _workflow(baseline, tmp_path)
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', 'example.invalid/worker@sha256:' + 'a' * 64)
    commits = {'app': OID, 'library': 'b' * 40}

    def replay_checkout(db, execution_id, step, configuration, root, *, require_active):
        require_active()
        assert step.key == 'checkout'
        return {'repositories': {source.alias: {'repository': source.repository, 'ref': source.ref,
                 'commit': commits[source.alias], 'branch': source.ref} for source in configuration.repos}}

    def replay_open(db, execution_id, task, step, configuration, pinned, authorize):
        authorize()
        assert step.key == 'verify' and pinned == commits
        with pytest.raises(ToolAccessError, match='this execution'):
            read_checkout(db, 'invalid-run', 'checkout')
        return {'container': 'offline-fixture', 'image': 'example.invalid/worker@sha256:' + 'a' * 64}

    def replay_script(container, argv, *, authorize, **kwargs):
        authorize()
        assert json.loads(argv[-1])['repository'] == 'app'
        return b'{"exit_code":0,"data":{"checked":true}}'

    monkeypatch.setattr(git_clone_runner, 'prepare_repositories', replay_checkout)
    monkeypatch.setattr(git_clone_runner, 'open_checkout_workspace', replay_open)
    monkeypatch.setattr(script_runner, 'capture_container_output', replay_script)
    monkeypatch.setattr(script_runner, 'close_workspace', lambda db, workspace: True)
    execution = engine.execute_workflow(workflow.id, user_context={'sub': 'atlas_ORG_ADMIN'})
    assert execution.status == 'COMPLETED', execution.error_message
    response = client.get(f'/api/v1/workflows/executions/{execution.id}', headers=auth())
    assert response.status_code == 200, response.text
    with db._get_connection() as conn:
        outputs = dict(conn.execute('SELECT step_key,output_data FROM workflow_step_runs WHERE execution_id=?',
                                    (execution.id,)))
    assert json.loads(outputs['checkout'])['repositories']['app']['commit'] == OID
    assert json.loads(outputs['verify'])['data'] == {'checked': True}


def test_git_clone_checks_all_source_permissions_before_fetch(baseline, monkeypatch, tmp_path):
    from workflows import git_clone_runner
    from workflows.execution_models import MCPGovernanceViolationError

    db, _, workflow, engine = _workflow(baseline, tmp_path)
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', 'example.invalid/worker@sha256:' + 'a' * 64)
    connector = db.get_mcp_connector('atlas_github')
    connector.configuration['allowed_repos'].remove('owner/other')
    db.save_mcp_connector(connector)

    def unexpected_checkout(*args, **kwargs):
        pytest.fail('Clone dispatched before all sources were authorized.')

    monkeypatch.setattr(git_clone_runner, 'prepare_repositories', unexpected_checkout)
    with pytest.raises(MCPGovernanceViolationError):
        engine.execute_workflow(workflow.id, user_context={'sub': 'atlas_ORG_ADMIN'})

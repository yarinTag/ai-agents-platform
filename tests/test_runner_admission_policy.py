"""Opt-in Sandbox Runner admission, profile resolution, and no-host-fallback tests."""
import json
import pytest

from runtime.execution_backends import (
    BackendUnavailable,
    ExecutionBackend,
    backend_catalog,
    require_backend,
)
from workflows.backend_policy import preflight_backends
from workflows.parser import WorkflowParser
from workflows.runner_admission import (
    RUNNER_PROFILES_ENV,
    RunnerAdmissionUnavailable,
    configured_runner_profiles,
    resolve_runner_profile,
)


def _profile(profile_id: str, cpu_millis: int, memory_mib: int, scratch_mib: int = 64):
    return {
        'schema_version': 1,
        'profile_id': profile_id,
        'revision': 1,
        'isolation': 'vm-isolated',
        'runtime_class': 'kata-qemu',
        'kubernetes_minor': 'v1.31',
        'image': 'registry.example.test/platform/runner@sha256:' + ('a' * 64),
        'uid': 10001,
        'gid': 10001,
        'cpu_millis': cpu_millis,
        'memory_mib': memory_mib,
        'runtime_cpu_overhead_millis': 250,
        'runtime_memory_overhead_mib': 256,
        'scratch_mib': scratch_mib,
        'deadline_seconds': 900,
    }


def _write_profiles(tmp_path):
    cfg = tmp_path / 'runner-profiles.json'
    cfg.write_text(
        json.dumps({
            'installation': 'pilot-cluster-1',
            'profiles': {
                'Standard': _profile('runner-standard', 1000, 1024),
                'Large': _profile('runner-large', 2000, 2048),
                'X-Large': _profile('runner-xlarge', 4000, 4096),
            },
        }),
        encoding='utf-8',
    )
    return cfg


def test_environment_profile_projection_uses_validated_limits(tmp_path, monkeypatch):
    from backend.api.agent_environments import list_environment_profiles
    config = _write_profiles(tmp_path)
    monkeypatch.setenv(RUNNER_PROFILES_ENV, str(config))
    response = list_environment_profiles(None)
    assert response['configured']
    assert response['profiles'][2] == dict(name='X-Large', cpu='4000m', memory='4096Mi', status='PINNED')
    config.write_text('{}', encoding='utf-8')
    response = list_environment_profiles(None)
    assert not response['configured'] and all(p['status'] == 'UNCONFIGURED' for p in response['profiles'])


def test_sandbox_runner_fails_closed_when_unconfigured(monkeypatch):
    monkeypatch.delenv(RUNNER_PROFILES_ENV, raising=False)
    catalog = {entry['id']: entry for entry in backend_catalog()}
    assert 'sandbox_runner' in catalog
    assert catalog['sandbox_runner']['configured'] is False
    with pytest.raises(BackendUnavailable):
        require_backend(ExecutionBackend.SANDBOX_RUNNER)
    with pytest.raises(RunnerAdmissionUnavailable):
        configured_runner_profiles()


def test_sandbox_runner_resolves_pinned_profiles_and_preflights_workflow(tmp_path, monkeypatch):
    cfg_path = _write_profiles(tmp_path)
    monkeypatch.setenv(RUNNER_PROFILES_ENV, str(cfg_path))

    catalog = {entry['id']: entry for entry in backend_catalog()}
    assert catalog['sandbox_runner']['configured'] is True
    assert require_backend('sandbox_runner').id == ExecutionBackend.SANDBOX_RUNNER

    # Playground is never permitted for Sandbox Runner.
    with pytest.raises(BackendUnavailable):
        require_backend('sandbox_runner', playground=True)

    # Machine size mapping: small -> Standard, medium -> Large, large -> X-Large.
    size_s, prof_s = resolve_runner_profile('small')
    size_m, prof_m = resolve_runner_profile('medium')
    size_l, prof_l = resolve_runner_profile('large')
    assert (size_s, prof_s.profile_id) == ('Standard', 'runner-standard')
    assert (size_m, prof_m.profile_id) == ('Large', 'runner-large')
    assert (size_l, prof_l.profile_id) == ('X-Large', 'runner-xlarge')

    # Unhashable / non-string machine_size raises RunnerAdmissionUnavailable (not TypeError).
    with pytest.raises(RunnerAdmissionUnavailable):
        resolve_runner_profile(['medium'])  # type: ignore[arg-type]

    # Preflight succeeds for a workflow step targeting sandbox_runner.
    definition = WorkflowParser.from_dict({
        'settings': {'execution_backend': 'sandbox_runner', 'machine_size': 'medium'},
        'steps': [
            {'id': 's1', 'agent_id': 'ag-1', 'prompt': 'Run isolated analysis'},
        ],
    })
    preflight_backends(definition)

    # Removing config makes preflight fail closed (never falls back to direct_api/host).
    monkeypatch.delenv(RUNNER_PROFILES_ENV, raising=False)
    with pytest.raises(ValueError):
        preflight_backends(definition)


def test_sandbox_runner_rejects_unpinned_image_duplicate_keys_and_relative_paths(tmp_path, monkeypatch):
    monkeypatch.setenv(RUNNER_PROFILES_ENV, 'relative/runner.json')
    with pytest.raises(RunnerAdmissionUnavailable):
        configured_runner_profiles()

    dup = tmp_path / 'dup.json'
    dup.write_text('{"installation":"a","installation":"b","profiles":{}}', encoding='utf-8')
    monkeypatch.setenv(RUNNER_PROFILES_ENV, str(dup))
    with pytest.raises(RunnerAdmissionUnavailable):
        configured_runner_profiles()

    bad = tmp_path / 'bad-runner.json'
    bad_prof = _profile('runner-standard', 1000, 1024)
    bad_prof['image'] = 'registry.example.test/platform/runner:latest'
    bad.write_text(
        json.dumps({
            'installation': 'pilot-cluster-1',
            'profiles': {
                'Standard': bad_prof,
                'Large': _profile('runner-large', 2000, 2048),
                'X-Large': _profile('runner-xlarge', 4000, 4096),
            },
        }),
        encoding='utf-8',
    )
    monkeypatch.setenv(RUNNER_PROFILES_ENV, str(bad))
    with pytest.raises(RunnerAdmissionUnavailable):
        configured_runner_profiles()


def test_runtime_execution_never_falls_back_to_host_for_sandbox_runner(tmp_path, monkeypatch):
    """Even with valid Runner profiles, local runtime execution fails closed without host fallback."""
    from datetime import datetime
    from config import AgentConfig
    from persistence import DatabaseManager
    from runtime.execution import TaskExecutor
    from runtime.models import AgentRun, TaskStatus

    cfg_path = _write_profiles(tmp_path)
    monkeypatch.setenv(RUNNER_PROFILES_ENV, str(cfg_path))
    db = DatabaseManager(str(tmp_path / 'runner-no-fallback.db'))
    db.create_organization('org-r', 'Org R', 'org-r')
    db.create_department('dept-r', 'Dept R', organization_id='org-r')
    agent = AgentConfig(
        id='ag-r', name='Runner Agent', description='Test', system_prompt='Test',
        model='default', organization_id='org-r', department_id='dept-r',
    )
    db.save_agent(agent)
    wf_def = json.dumps({
        'settings': {'execution_backend': 'sandbox_runner', 'machine_size': 'medium'},
        'steps': [{'id': 's1', 'agent_id': 'ag-r', 'prompt': 'Hello'}],
    })
    db.create_workflow('wf-r', 'Runner WF', department_id='dept-r', organization_id='org-r',
                       definition_json=wf_def, is_active=True)
    db.create_workflow_execution('exec-r', 'wf-r', 'MANUAL', department_id='dept-r', status='RUNNING')
    now = datetime.now()
    run = AgentRun('wf_task_r', 'ag-r', None, 'Hello', TaskStatus.QUEUED, now, organization_id='org-r')
    db.save_task_run(run)
    with db._get_connection() as conn:
        conn.execute(
            """INSERT INTO workflow_step_runs
               (id, execution_id, step_key, agent_id, status, task_run_id, input_data)
               VALUES ('step-r', 'exec-r', 's1', 'ag-r', 'RUNNING', 'wf_task_r', 'Hello')"""
        )
        conn.commit()

    class _Services:
        complete = None
        def database(self):
            return db
        def emit(self, *_args, **_kwargs):
            raise AssertionError('Should not emit or start host execution for sandbox_runner')
        def resolve_model(self, model):
            return model

    class _Subs:
        def close_run(self, _run_id):
            pass

    class _Adapter:
        services = _Services()
        on_task_completed = None
        _runs = {'wf_task_r': run}
        _processes = {}
        _stop_events = {}
        _readers = {}
        _stderr_threads = {}
        _event_queues = {}
        _reader_threads = {}
        _execution_threads = {}
        _subscriptions = _Subs()
        _shutting_down = False
        _callbacks = {}
        def _invoke_completion_callback(self, *_args, **_kwargs):
            pass

    TaskExecutor(_Adapter())._execute_locked('wf_task_r', agent, None, 'Hello', None, False)
    assert run.status == TaskStatus.FAILED
    assert 'host fallback is forbidden' in (run.error or '')

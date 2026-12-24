"""Opt-in Sandbox Runner admission and profile resolution contract tests."""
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


def test_sandbox_runner_rejects_unpinned_image_or_relative_config(tmp_path, monkeypatch):
    monkeypatch.setenv(RUNNER_PROFILES_ENV, 'relative/runner.json')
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

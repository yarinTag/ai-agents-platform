"""Startup storage backend selection and fail-closed authority contract tests."""
import json
import pytest

from storage.backend_selection import (
    BACKEND_CONFIG_ENV,
    BackendSelectionError,
    resolve_storage_backend,
    verify_active_authority,
)


def test_default_backend_is_sqlite_when_unconfigured(monkeypatch):
    monkeypatch.delenv(BACKEND_CONFIG_ENV, raising=False)
    cfg = resolve_storage_backend()
    assert cfg.backend == 'sqlite'
    proof = verify_active_authority(cfg)
    assert proof.backend == 'sqlite'
    assert proof.recovery_epoch == 1


def test_postgres_backend_config_validation_fails_closed(tmp_path, monkeypatch):
    dsn = tmp_path / 'pg.dsn'
    dsn.write_text('postgresql://user:pass@127.0.0.1:5432/db', encoding='utf-8')
    cfg_file = tmp_path / 'backend.json'
    monkeypatch.setenv(BACKEND_CONFIG_ENV, str(cfg_file))

    valid = {
        'backend': 'postgres',
        'organization_id': 'org-a',
        'recovery_epoch': 2,
        'authority_decision_id': 'a' * 32,
        'namespace': 'tenant_live',
        'target_dsn_file': str(dsn),
        'profile': 'workflow-history',
    }
    cfg_file.write_text(json.dumps(valid), encoding='utf-8')
    resolved = resolve_storage_backend()
    assert resolved.backend == 'postgres'
    assert resolved.organization_id == 'org-a'
    assert resolved.recovery_epoch == 2
    assert resolved.namespace == 'tenant_live'

    # Reject public namespace, invalid epoch, relative dsn path, bad decision id, extra keys.
    for mutation in (
        {'namespace': 'public'},
        {'namespace': 'pg_internal'},
        {'recovery_epoch': 0},
        {'recovery_epoch': True},
        {'authority_decision_id': 'not-hex'},
        {'target_dsn_file': 'relative/pg.dsn'},
        {'profile': 'unknown'},
        {'extra_key': 'unexpected'},
    ):
        bad = {**valid, **mutation}
        cfg_file.write_text(json.dumps(bad), encoding='utf-8')
        with pytest.raises(BackendSelectionError):
            resolve_storage_backend()

    # Relative config file path fails closed.
    monkeypatch.setenv(BACKEND_CONFIG_ENV, 'relative/backend.json')
    with pytest.raises(BackendSelectionError):
        resolve_storage_backend()


def test_sqlite_backend_rejects_unexpected_fields(tmp_path, monkeypatch):
    cfg_file = tmp_path / 'sqlite.json'
    cfg_file.write_text(json.dumps({'backend': 'sqlite', 'unexpected': 1}), encoding='utf-8')
    monkeypatch.setenv(BACKEND_CONFIG_ENV, str(cfg_file))
    with pytest.raises(BackendSelectionError):
        resolve_storage_backend()

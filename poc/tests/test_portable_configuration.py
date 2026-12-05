"""Portable defaults against real SQLite and real temporary Git repositories."""
import json
import subprocess

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from backend.api.mcp_discovery import discover_resources
from backend.api.mcp_models import ResourceDiscoveryRequest
from backend.api.workflows_generation import generate_workflow_definition
from backend.api.workflows_models import WorkflowGenerateRequest
from persistence import DatabaseManager
import persistence
from skills_service import get_skills_search_roots
from integrations.channels import resolve_telegram_target


@pytest.fixture
def database(tmp_path):
    return DatabaseManager(str(tmp_path / 'portable.sqlite'))


def discover(database, provider='local_git'):
    request = Request({'type': 'http', 'headers': []})
    configuration = {'mode': 'local'} if provider == 'git' else None
    return discover_resources(ResourceDiscoveryRequest(provider=provider,
        configuration=configuration), request, database)


@pytest.mark.parametrize('provider', ['git', 'local_git'])
def test_local_discovery_has_no_implicit_host_directory(database, monkeypatch, tmp_path, provider):
    subprocess.run(['git', 'init', str(tmp_path / 'repository')], check=True, capture_output=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('PLATFORM_LOCAL_GIT_ROOT', raising=False)
    assert discover(database, provider) == {'provider': 'local_git', 'repositories': []}


def test_local_discovery_uses_only_explicit_server_root(database, monkeypatch, tmp_path):
    root = tmp_path / 'configured'
    root.mkdir()
    repository = root / 'repository'
    subprocess.run(['git', 'init', str(repository)], check=True, capture_output=True)
    subprocess.run(['git', 'init', str(tmp_path / 'outside')], check=True, capture_output=True)
    (root / 'ordinary-directory').mkdir()
    monkeypatch.setenv('PLATFORM_LOCAL_GIT_ROOT', str(root))
    repos = discover(database)['repositories']
    assert len(repos) == 1
    assert repos[0]['path'] == str(repository)
    assert repos[0]['name'] == 'repository' and repos[0]['source'] == 'local'


@pytest.mark.parametrize('value', ['', '   ', 'missing-directory'])
def test_invalid_or_empty_local_root_does_not_fall_back(database, monkeypatch, value):
    monkeypatch.setenv('PLATFORM_LOCAL_GIT_ROOT', value)
    assert discover(database)['repositories'] == []


@pytest.mark.parametrize('target', [None, '', '   '])
def test_repository_template_requires_explicit_target(database, target):
    request = WorkflowGenerateRequest(template_type='telegram_github_daily_report', target_repo=target)
    with pytest.raises(HTTPException) as rejected:
        generate_workflow_definition(request, database)
    assert rejected.value.status_code == 400
    assert 'target_repo' in rejected.value.detail


def test_repository_template_preserves_requested_target(database):
    request = WorkflowGenerateRequest(template_type='telegram_github_daily_report',
        target_repo=' example-org/requested-repo ', channel_id='configured-channel')
    response = generate_workflow_definition(request, database)
    definition = json.loads(response.definition_json)
    assert 'example-org/requested-repo' in response.name
    assert definition['skills'][0]['location'] == 'https://github.com/example-org/requested-repo.git'
    assert all('example-org/example-repo' not in step['prompt_template'] for step in definition['steps'])


def test_generator_does_not_invent_a_channel_destination(database):
    request = WorkflowGenerateRequest(template_type='telegram_github_daily_report',
        target_repo='example-org/requested-repo')
    response = generate_workflow_definition(request, database)
    assert 'channel_binding' not in json.loads(response.definition_json)['metadata']


def test_skill_roots_do_not_scan_unconfigured_home_projects(database, monkeypatch, tmp_path):
    monkeypatch.setattr(persistence, 'db_manager', database)
    home = tmp_path / 'home'
    private = home / 'Projects' / 'private-project' / 'skills'
    private.mkdir(parents=True)
    explicit = tmp_path / 'explicit-skills'
    explicit.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('USERPROFILE', str(home))
    monkeypatch.setenv('SKILLS_REPO_PATH', str(explicit))
    monkeypatch.delenv('MARKETPLACE_PATH', raising=False)
    monkeypatch.delenv('SKILLS_SCAN_PATHS', raising=False)
    roots = get_skills_search_roots()
    assert explicit.resolve() in roots
    assert private.resolve() not in roots
    assert not any(root.is_relative_to(home) for root in roots)


def test_display_label_is_not_remapped_to_a_configured_destination():
    configuration = {'chat_id': '-1001234567890', 'allowed_channels': ['-1001234567890']}
    assert resolve_telegram_target(configuration, 'Example_display_label') == 'Example_display_label'

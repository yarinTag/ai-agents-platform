"""Closed engine admission tests. No CLI, provider or worker is launched."""
import pytest

from runtime.coding_harnesses import HarnessExecutionRequest, HarnessSecurityError, get_default_harness_registry
from runtime.execution_backends import BackendUnavailable, backend_catalog, require_backend
from runtime.claude_hosted.policy import configured_image
from runtime.direct_config import configuration
from workflows.backend_policy import preflight_backends
from workflows.parser import WorkflowParser


@pytest.mark.parametrize('engine', ['claude_code', 'codex_cli', 'cursor_agent', 'direct_api', 'sandbox_runner'])
def test_closed_catalog_and_execution_agree(monkeypatch, engine):
    monkeypatch.setenv('PLATFORM_CONNECTIVITY', 'air_gapped')
    monkeypatch.setenv('PLATFORM_ENABLE_CLAUDE_SDK', 'true')
    monkeypatch.setenv('PLATFORM_CLAUDE_SDK_IMAGE', 'local/test@sha256:' + 'a' * 64)
    item = next(row for row in backend_catalog() if row['id'] == engine)
    assert not item['configured'] and not item['supports_session_resume']
    with pytest.raises(BackendUnavailable) as exc:
        require_backend(engine)
    assert str(exc.value) == item['configuration_error'] == item['unavailable_reason']
    definition = WorkflowParser.from_dict({'name': 'closed', 'settings': {'execution_backend': engine},
        'steps': [{'key': 'check', 'agent_id': 'agent', 'prompt_template': 'Read.'}]})
    with pytest.raises(ValueError):
        preflight_backends(definition)


@pytest.mark.parametrize('mode', ['air_gapped', 'air-gap', ''])
def test_closed_and_invalid_modes_block_before_credential_or_workspace_access(monkeypatch, mode, tmp_path):
    monkeypatch.setenv('PLATFORM_CONNECTIVITY', mode)
    with pytest.raises(ValueError, match='Anthropic broker|connectivity'):
        configured_image()
    with pytest.raises(ValueError, match='external services|connectivity'):
        configuration('direct_openai')
    request = HarnessExecutionRequest(organization_id='org', attempt_id='attempt',
        workspace_root=str(tmp_path), working_dir='missing', prompt='Read.', capability_token='invalid')
    registry = get_default_harness_registry()
    for engine in ('codex_cli', 'cursor_agent'):
        with pytest.raises(HarnessSecurityError, match='Codex|Cursor|connectivity'):
            registry.get(engine).prepare_sandbox(request)
    assert not list(tmp_path.iterdir())

"""Host-controlled engine eligibility. Deployment mode never comes from workflow YAML."""
import os
from types import MappingProxyType


CLOSED_DECISIONS = MappingProxyType({
    'claude_code': 'Claude Code SDK 0.2.177 / CLI 2.1.317 uses the external Anthropic broker. '
                   'No customer-local inference route has been accepted.',
    'codex_cli': 'Codex CLI has no pinned Job image, customer-local model binding or verified cancellation receipt.',
    'cursor_agent': 'Cursor Agent has no approved offline build, service authentication or inference residency proof.',
    'antigravity_cli': 'Antigravity has no approved isolated Job integration.',
    'direct_api': 'The built-in Direct API providers target external services. An approved internal model is required.',
    'sandbox_runner': 'Isolated cluster dispatch has not been accepted for this installation.',
})


def connectivity():
    mode = os.environ.get('PLATFORM_CONNECTIVITY', 'connected')
    if mode not in ('connected', 'air_gapped'):
        raise ValueError('Invalid deployment connectivity. Expected connected or air_gapped.')
    return mode


def blocked_reason(engine):
    try:
        mode = connectivity()
    except ValueError as exc:
        return str(exc)
    if mode == 'air_gapped':
        return CLOSED_DECISIONS.get(engine, 'Engine unavailable in the closed deployment profile.')
    return None


def enforce_engine(engine):
    reason = blocked_reason(engine)
    if reason:
        raise ValueError(reason)

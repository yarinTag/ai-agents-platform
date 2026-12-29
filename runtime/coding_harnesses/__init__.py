"""Unified coding harness contracts and default registry (Codex CLI & Cursor Agent)."""
from .codex_harness import CodexHarnessAdapter
from .contract import (
    CodingHarnessAdapter,
    HarnessExecutionRequest,
    HarnessExecutionResult,
    HarnessRegistry,
    HarnessSecurityError,
    PatchEvidence,
    SandboxHandle,
    TerminationReceipt,
)
from .cursor_harness import CursorHarnessAdapter


def get_default_harness_registry(*, conn=None, secret_key: str | None = None, executor=None) -> HarnessRegistry:
    registry = HarnessRegistry()
    registry.register(CodexHarnessAdapter(conn=conn, secret_key=secret_key, executor=executor))
    registry.register(CursorHarnessAdapter(conn=conn, secret_key=secret_key, executor=executor))
    return registry


__all__ = [
    'CodexHarnessAdapter',
    'CodingHarnessAdapter',
    'CursorHarnessAdapter',
    'HarnessExecutionRequest',
    'HarnessExecutionResult',
    'HarnessRegistry',
    'HarnessSecurityError',
    'PatchEvidence',
    'SandboxHandle',
    'TerminationReceipt',
    'get_default_harness_registry',
]

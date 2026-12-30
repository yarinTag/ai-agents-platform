"""Codex CLI bounded coding harness adapter."""
from __future__ import annotations

from types import MappingProxyType

from .contract import (
    CodingHarnessAdapter,
    HarnessExecutionRequest,
    HarnessExecutionResult,
    HarnessSecurityError,
    SandboxHandle,
    validate_allowed_flags,
    validate_model_name,
)

ALLOWED_CODEX_APPROVAL_MODES: frozenset[str] = frozenset({'suggest', 'auto-edit'})
DEFAULT_CODEX_MODEL = 'o3-mini'


class CodexHarnessAdapter(CodingHarnessAdapter):
    """Runs OpenAI Codex CLI with pinned flags, stripped env, and verified patch output."""

    harness_id = 'codex_cli'
    ALLOWED_EXTRA_FLAGS = MappingProxyType({
        '--verbose': 'flag', '--max-turns': 'pos_int', '--timeout': 'pos_int',
    })

    def build_argv(self, handle: SandboxHandle, request: HarnessExecutionRequest) -> tuple[str, ...]:
        mode = (request.approval_mode or 'suggest').strip()
        if mode not in ALLOWED_CODEX_APPROVAL_MODES:
            raise HarnessSecurityError(f'Disallowed Codex approval mode: {mode!r}.')
        model = validate_model_name(request.model or DEFAULT_CODEX_MODEL, allow_empty=False)
        safe_extra = validate_allowed_flags(request.extra_args, self.ALLOWED_EXTRA_FLAGS)
        if not isinstance(request.prompt, str) or not request.prompt.strip() or '\x00' in request.prompt:
            raise HarnessSecurityError('Codex prompt must be a non-empty NUL-free string.')
        return (
            'codex',
            '--approval-mode', mode,
            '--quiet',
            '--model', model,
            *safe_extra,
            '--',
            request.prompt,
        )

    def prepare_sandbox(self, request: HarnessExecutionRequest) -> SandboxHandle:
        mode = (request.approval_mode or 'suggest').strip()
        if mode not in ALLOWED_CODEX_APPROVAL_MODES:
            raise HarnessSecurityError(f'Disallowed Codex approval mode: {mode!r}.')
        validate_model_name(request.model or DEFAULT_CODEX_MODEL, allow_empty=False)
        validate_allowed_flags(request.extra_args, self.ALLOWED_EXTRA_FLAGS)
        return self._prepare_base_handle(request)

    def run_edit_step(self, handle: SandboxHandle, request: HarnessExecutionRequest) -> HarnessExecutionResult:
        argv = self.build_argv(handle, request)
        return self._execute_with_argv(handle, request, argv)

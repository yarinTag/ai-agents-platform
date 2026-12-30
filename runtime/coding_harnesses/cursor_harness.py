"""Cursor Agent bounded coding harness adapter."""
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


ALLOWED_CURSOR_APPROVAL_MODES: frozenset[str] = frozenset({'suggest', 'auto-edit'})


class CursorHarnessAdapter(CodingHarnessAdapter):
    """Runs Cursor Agent CLI in non-interactive JSON mode with pinned workspace and stripped env."""

    harness_id = 'cursor_agent'
    ALLOWED_EXTRA_FLAGS = MappingProxyType({
        '--verbose': 'flag', '--max-turns': 'pos_int', '--timeout': 'pos_int',
    })

    @staticmethod
    def _validate_approval_mode(approval_mode: str) -> str:
        mode = (approval_mode or 'suggest').strip()
        if mode not in ALLOWED_CURSOR_APPROVAL_MODES:
            raise HarnessSecurityError(f'Disallowed Cursor approval mode: {mode!r}.')
        return mode

    def build_argv(self, handle: SandboxHandle, request: HarnessExecutionRequest) -> tuple[str, ...]:
        self._validate_approval_mode(request.approval_mode)
        safe_extra = validate_allowed_flags(request.extra_args, self.ALLOWED_EXTRA_FLAGS)
        model = validate_model_name(request.model, allow_empty=True)
        if not isinstance(request.prompt, str) or not request.prompt.strip() or '\x00' in request.prompt:
            raise HarnessSecurityError('Cursor Agent prompt must be a non-empty NUL-free string.')
        argv: list[str] = [
            'cursor-agent',
            '--print',
            '--output-format', 'json',
            '--workspace', str(handle.working_dir),
        ]
        if model:
            argv.extend(['--model', model])
        argv.extend(safe_extra)
        argv.extend(['--', request.prompt])
        return tuple(argv)

    def prepare_sandbox(self, request: HarnessExecutionRequest) -> SandboxHandle:
        self._validate_approval_mode(request.approval_mode)
        validate_allowed_flags(request.extra_args, self.ALLOWED_EXTRA_FLAGS)
        validate_model_name(request.model, allow_empty=True)
        return self._prepare_base_handle(request)

    def run_edit_step(self, handle: SandboxHandle, request: HarnessExecutionRequest) -> HarnessExecutionResult:
        argv = self.build_argv(handle, request)
        return self._execute_with_argv(handle, request, argv)

"""Unified contract, containment guards, and patch evidence for coding harnesses."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
import difflib, hashlib, os, re, shutil, signal, subprocess, time
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Iterable

from backend.security.attempt_capabilities import AttemptCapabilityError, verify_attempt_token
from runtime.env_hygiene import strip_secrets

MAX_TIMEOUT_SECONDS, MAX_PATCH_BYTES = 600, 512 * 1024
MAX_SNAPSHOT_FILES, MAX_SNAPSHOT_BYTES = 200, 1024 * 1024
DEFAULT_REQUIRED_CAPABILITY = 'harness.edit'
PROHIBITED_FLAGS: frozenset[str] = frozenset({
    '--dangerously-skip-permissions', '--dangerously-bypass-approvals-and-sandbox',
    '--allow-dangerously-skip-permissions', '--yolo', '--full-auto', '--no-sandbox',
    '--disable-sandbox', '--trust-all', '--force-approve', '--skip-permissions', '--bypass-approvals', '-y',
})
_SAFE_BASE_ENV_KEYS = frozenset({'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR', 'LANG', 'LC_ALL', 'NO_COLOR', 'TERM'})
_DENIED_ENV_KEYS = frozenset({
    'PATH', 'NODE_OPTIONS', 'LD_PRELOAD', 'LD_LIBRARY_PATH', 'DYLD_INSERT_LIBRARIES', 'DYLD_LIBRARY_PATH',
    'COMSPEC', 'PATHEXT', 'HOME', 'USERPROFILE', 'SHELL', 'ENV', 'BASH_ENV', 'PROMPT_COMMAND',
})
_SAFE_SYSTEM_PATH = os.defpath
_DENIED_ENV_PREFIXES: tuple[str, ...] = ('PYTHON', 'GIT_')
_GIT_HARDENING_ARGS: tuple[str, ...] = (
    '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null', '-c', 'core.pager=cat', '-c', 'diff.external=',
)
_IGNORED_DIRS = frozenset({'.git', 'node_modules', '__pycache__', '.venv', 'venv'})
_MODEL_PATTERN, _POS_INT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'), re.compile(r'^[1-9][0-9]{0,4}$')


class HarnessSecurityError(PermissionError):
    """Raised when a harness invocation violates workspace, flag, or capability rules."""


@dataclass(frozen=True)
class HarnessExecutionRequest:
    organization_id: str; attempt_id: str; workspace_root: str; working_dir: str; prompt: str; capability_token: str
    required_capability: str = DEFAULT_REQUIRED_CAPABILITY; model: str = ''; approval_mode: str = 'suggest'
    timeout_seconds: int = 120; extra_args: tuple[str, ...] = (); env_allowlist: tuple[str, ...] = ()
    env_overrides: dict[str, str] = field(default_factory=dict); max_output_bytes: int = 256 * 1024

@dataclass(frozen=True)
class TerminationReceipt:
    harness_id: str; attempt_id: str; terminated: bool; exit_code: int | None; timed_out: bool; verified_at: str
    pid: int | None = None; detail: str = ''

@dataclass(frozen=True)
class PatchEvidence:
    harness_id: str; attempt_id: str; unified_diff: str; patch_sha256: str
    changed_files: tuple[str, ...]; byte_length: int; truncated: bool; captured_at: str

@dataclass
class SandboxHandle:
    harness_id: str; organization_id: str; attempt_id: str; workspace_root: Path; working_dir: Path
    token_id: str; is_git_repo: bool; baseline_files: dict[str, str]; prepared_at: str
    last_pid: int | None = None; last_exit_code: int | None = None
    terminated: bool = False; timed_out: bool = False; termination_detail: str = ''

@dataclass(frozen=True)
class HarnessExecutionResult:
    harness_id: str; attempt_id: str; exit_code: int; stdout: str; stderr: str
    timed_out: bool; duration_ms: int; argv: tuple[str, ...]; termination: TerminationReceipt
    patch: PatchEvidence | None = None


def _utc_iso() -> str: return datetime.now(timezone.utc).isoformat()
def validate_timeout_seconds(timeout_seconds: int) -> int:
    if type(timeout_seconds) is not int or timeout_seconds <= 0 or timeout_seconds > MAX_TIMEOUT_SECONDS:
        raise HarnessSecurityError(f'timeout_seconds must be an integer between 1 and {MAX_TIMEOUT_SECONDS}.')
    return timeout_seconds
def validate_model_name(model: str, *, allow_empty: bool = True) -> str:
    cleaned = (model or '').strip()
    if not cleaned:
        if allow_empty:
            return ''
        raise HarnessSecurityError('A valid model identifier is required.')
    if not _MODEL_PATTERN.fullmatch(cleaned):
        raise HarnessSecurityError(f'Invalid harness model identifier: {cleaned!r}.')
    return cleaned
def _is_denied_env_key(name: str) -> bool:
    upper = name.upper()
    return upper in _DENIED_ENV_KEYS or upper.startswith(_DENIED_ENV_PREFIXES)


def validate_allowed_flags(args: Iterable[str], allowed_flags: Mapping[str, str]) -> tuple[str, ...]:
    items = list(args)
    for raw in items:
        if not isinstance(raw, str) or '\x00' in raw:
            raise HarnessSecurityError('Harness arguments must be NUL-free strings.')
    validated: list[str] = []
    i = 0
    while i < len(items):
        raw = items[i]
        if raw == '--':
            raise HarnessSecurityError('Argument terminator "--" is forbidden in extra_args.')
        if not raw.startswith('--'):
            raise HarnessSecurityError(f'Disallowed harness argument or short flag: {raw!r}.')
        has_eq = '=' in raw
        flag, eq_val = raw.split('=', 1) if has_eq else (raw, '')
        if flag.lower() in PROHIBITED_FLAGS:
            raise HarnessSecurityError(f'Prohibited harness flag rejected: {flag}.')
        spec = allowed_flags.get(flag)
        if spec is None:
            raise HarnessSecurityError(f'Flag is not allowlisted in extra_args: {flag}.')
        if spec == 'flag':
            if has_eq:
                raise HarnessSecurityError(f'Flag {flag} does not accept a value.')
            validated.append(flag)
            i += 1
        elif spec == 'pos_int':
            if has_eq:
                val, i = eq_val, i + 1
            elif i + 1 < len(items):
                val, i = items[i + 1], i + 2
            else:
                raise HarnessSecurityError(f'Flag {flag} requires a positive integer value.')
            limit = MAX_TIMEOUT_SECONDS if flag == '--timeout' else 1000
            if not _POS_INT_RE.fullmatch(val) or int(val) > limit:
                raise HarnessSecurityError(f'Flag {flag} requires an integer between 1 and {limit}.')
            validated.extend([raw] if has_eq else [flag, val])
        else:
            raise HarnessSecurityError(f'Unsupported flag spec for {flag}.')
    return tuple(validated)


def resolve_contained_workspace(workspace_root: str | Path, working_dir: str | Path) -> tuple[Path, Path]:
    """Ensure working_dir stays strictly inside workspace_root without '..' or symlink escape."""
    raw_root, raw_work = str(workspace_root), str(working_dir)
    if not raw_root or not raw_work or '\x00' in raw_root or '\x00' in raw_work:
        raise HarnessSecurityError('Workspace paths must be non-empty NUL-free strings.')
    root = Path(raw_root).resolve(strict=True)
    if not root.is_dir():
        raise HarnessSecurityError('workspace_root must be an existing directory.')
    work_path = Path(raw_work)
    if '..' in work_path.parts:
        raise HarnessSecurityError('Path traversal ("..") is prohibited in working_dir.')
    if work_path.is_absolute():
        candidate = work_path
        try:
            rel_parts = candidate.relative_to(root).parts
        except ValueError:
            try:
                rel_parts = candidate.resolve(strict=False).relative_to(root).parts
            except ValueError as exc:
                raise HarnessSecurityError('working_dir escapes workspace_root.') from exc
    else:
        rel_parts, candidate = work_path.parts, root / work_path
    cursor = root
    for part in rel_parts:
        if part in ('', '.'):
            continue
        if part == '..':
            raise HarnessSecurityError('Path traversal ("..") is prohibited in working_dir.')
        cursor = cursor / part
        if cursor.is_symlink() and not cursor.resolve(strict=False).is_relative_to(root):
            raise HarnessSecurityError(f'Symlink escape rejected: {cursor}.')
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_dir():
        raise HarnessSecurityError('working_dir must be an existing directory inside workspace_root.')
    return root, resolved


def build_stripped_env(
    base_env: dict[str, str] | os._Environ[str],
    *,
    allowlist: Iterable[str] = (),
    overrides: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build a minimal subprocess env with only safe OS keys and explicitly allowlisted names."""
    explicit = {name.strip() for name in allowlist if isinstance(name, str) and name.strip()}
    for name in explicit:
        if '=' in name or '\x00' in name:
            raise HarnessSecurityError(f'Invalid environment variable name: {name!r}.')
        if _is_denied_env_key(name):
            raise HarnessSecurityError(f'Environment variable {name!r} is forbidden in env_allowlist.')
    selected = {
        k: str(v) for k, v in base_env.items()
        if not _is_denied_env_key(k) and (k in _SAFE_BASE_ENV_KEYS or k in explicit)
    }
    for key, value in (overrides or {}).items():
        if not isinstance(key, str) or _is_denied_env_key(key):
            raise HarnessSecurityError(f'Environment variable {key!r} is forbidden in env_overrides.')
        if key not in explicit:
            raise HarnessSecurityError(f'Environment override {key!r} must be listed in env_allowlist.')
        if not isinstance(value, str) or '\x00' in value:
            raise HarnessSecurityError(f'Invalid environment override value for {key!r}.')
        selected[key] = value
    env = strip_secrets(selected, keep=explicit)
    # Re-filter so PLATFORM_AGENT_ENV_PASSTHROUGH cannot widen the caller's allowlist.
    result = {k: v for k, v in env.items() if not _is_denied_env_key(k) and (k in _SAFE_BASE_ENV_KEYS or k in explicit)}
    if os.name != 'nt' and _SAFE_SYSTEM_PATH:
        result['PATH'] = _SAFE_SYSTEM_PATH
    return result


def verify_harness_capability(
    conn: Any,
    token: str,
    *,
    secret_key: str | None,
    expected_org_id: str,
    expected_attempt_id: str,
    required_capability: str = DEFAULT_REQUIRED_CAPABILITY,
    now: datetime | None = None,
) -> dict[str, Any]:
    if conn is None or not secret_key:
        raise AttemptCapabilityError('Harness capability verification database and secret key are required.')
    if not isinstance(token, str) or not token.strip():
        raise AttemptCapabilityError('Missing attempt capability token.')
    return verify_attempt_token(
        conn, token.strip(), required_capability=required_capability, secret_key=secret_key,
        expected_org_id=expected_org_id, expected_attempt_id=expected_attempt_id, now=now,
    )


def _git(working_dir: Path, *args: str, timeout: int = 10) -> subprocess.CompletedProcess[str] | None:
    git_bin = shutil.which('git')
    if not git_bin:
        return None
    env = build_stripped_env(os.environ)
    env.update({
        'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_ATTR_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0',
    })
    try:
        return subprocess.run(
            [git_bin, *_GIT_HARDENING_ARGS, *args], cwd=str(working_dir), env=env,
            capture_output=True, text=True, timeout=timeout, shell=False, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def capture_workspace_snapshot(working_dir: Path) -> tuple[bool, dict[str, str]]:
    """Capture a bounded text snapshot for diffing non-git directories and untracked files."""
    probe = _git(working_dir, 'rev-parse', '--is-inside-work-tree')
    is_git = bool(probe and probe.returncode == 0 and probe.stdout.strip() == 'true')
    files: dict[str, str] = {}
    total_bytes = 0
    for dirpath, dirnames, filenames in os.walk(working_dir, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS)
        for name in sorted(filenames):
            if len(files) >= MAX_SNAPSHOT_FILES or total_bytes >= MAX_SNAPSHOT_BYTES:
                return is_git, files
            full = Path(dirpath) / name
            if full.is_symlink():
                continue
            try:
                raw = full.read_bytes()
            except OSError:
                continue
            if b'\x00' in raw or total_bytes + len(raw) > MAX_SNAPSHOT_BYTES:
                continue
            files[full.relative_to(working_dir).as_posix()] = raw.decode('utf-8', errors='replace')
            total_bytes += len(raw)
    return is_git, files


def _untracked_git_diff(working_dir: Path, baseline_files: dict[str, str]) -> tuple[str, list[str]]:
    proc = _git(working_dir, 'ls-files', '--others', '--exclude-standard')
    if not proc or proc.returncode != 0:
        return '', []
    chunks, changed = [], []
    for rel in sorted(line.strip() for line in proc.stdout.splitlines() if line.strip()):
        full = working_dir / rel
        if not full.is_file() or full.is_symlink() or not full.resolve(strict=False).is_relative_to(working_dir):
            continue
        try:
            current = full.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        if rel in baseline_files and baseline_files[rel] == current:
            continue
        fromfile = f'a/{rel}' if rel in baseline_files else '/dev/null'
        diff = ''.join(difflib.unified_diff(
            baseline_files.get(rel, '').splitlines(keepends=True),
            current.splitlines(keepends=True), fromfile=fromfile, tofile=f'b/{rel}',
        ))
        if diff:
            chunks.append(diff)
            changed.append(rel)
    return ''.join(chunks), changed


def build_patch_evidence(handle: SandboxHandle, *, max_patch_bytes: int = MAX_PATCH_BYTES) -> PatchEvidence:
    changed: list[str] = []
    diff_parts: list[str] = []
    if handle.is_git_repo:
        diff_proc = _git(handle.working_dir, 'diff', '--no-ext-diff', '--no-textconv', '--no-color', 'HEAD', timeout=15)
        if diff_proc and diff_proc.returncode == 0 and diff_proc.stdout:
            diff_parts.append(diff_proc.stdout)
            names = _git(handle.working_dir, 'diff', '--no-ext-diff', '--no-textconv', '--name-only', 'HEAD')
            if names and names.returncode == 0:
                changed.extend(line.strip() for line in names.stdout.splitlines() if line.strip())
        untracked_diff, untracked_files = _untracked_git_diff(handle.working_dir, handle.baseline_files)
        if untracked_diff:
            diff_parts.append(untracked_diff)
            changed.extend(untracked_files)
    else:
        _, current_files = capture_workspace_snapshot(handle.working_dir)
        for rel in sorted(set(handle.baseline_files) | set(current_files)):
            old, new = handle.baseline_files.get(rel), current_files.get(rel)
            if old == new:
                continue
            part = ''.join(difflib.unified_diff(
                (old or '').splitlines(keepends=True), (new or '').splitlines(keepends=True),
                fromfile=f'a/{rel}' if old is not None else '/dev/null',
                tofile=f'b/{rel}' if new is not None else '/dev/null',
            ))
            if part:
                diff_parts.append(part)
                changed.append(rel)

    diff_bytes = ''.join(diff_parts).encode('utf-8')
    digest = hashlib.sha256(diff_bytes).hexdigest()
    truncated = len(diff_bytes) > max_patch_bytes
    retained = diff_bytes[:max_patch_bytes].decode('utf-8', errors='replace') if truncated else diff_bytes.decode('utf-8')
    return PatchEvidence(
        harness_id=handle.harness_id, attempt_id=handle.attempt_id, unified_diff=retained,
        patch_sha256=digest, changed_files=tuple(sorted(set(changed))),
        byte_length=len(diff_bytes), truncated=truncated, captured_at=_utc_iso(),
    )


def _terminate_process_group(proc: subprocess.Popen[bytes]) -> None:
    if os.name == 'nt':
        try:
            res = subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, timeout=5, shell=False, check=False)
            if res.returncode != 0 and proc.poll() is None:
                proc.kill()
        except (OSError, subprocess.SubprocessError):
            proc.kill()
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        proc.kill()


def run_bounded_subprocess(
    argv: tuple[str, ...], *, cwd: Path, env: dict[str, str], timeout_seconds: int,
    max_output_bytes: int, executor: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if executor is not None:
        outcome = executor(argv, cwd=cwd, env=env, timeout_seconds=timeout_seconds)
        return {
            'exit_code': int(outcome['exit_code']), 'stdout': str(outcome.get('stdout', ''))[:max_output_bytes],
            'stderr': str(outcome.get('stderr', ''))[:max_output_bytes], 'timed_out': bool(outcome.get('timed_out', False)),
            'pid': outcome.get('pid'), 'terminated': bool(outcome.get('terminated', True)),
        }
    cmd = list(argv)
    if cmd:
        if not os.path.isabs(cmd[0]):
            cmd[0] = shutil.which(cmd[0]) or cmd[0]
        if os.path.splitext(cmd[0])[1].lower() in ('.cmd', '.bat'):
            raise HarnessSecurityError(f'Batch script shim rejected; direct executable required: {cmd[0]!r}.')
    popen_kwargs: dict[str, Any] = {
        'cwd': str(cwd), 'env': env, 'stdin': subprocess.DEVNULL,
        'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE, 'shell': False, 'text': False,
    }
    if os.name == 'nt':
        popen_kwargs['creationflags'] = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    else:
        popen_kwargs['start_new_session'] = True
    proc = subprocess.Popen(cmd, **popen_kwargs)
    timed_out = False
    try:
        out_b, err_b = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate_process_group(proc)
        try:
            out_b, err_b = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            out_b, err_b = b'', b''
    return {
        'exit_code': proc.returncode if proc.returncode is not None else -1,
        'stdout': (out_b or b'')[:max_output_bytes].decode('utf-8', errors='replace'),
        'stderr': (err_b or b'')[:max_output_bytes].decode('utf-8', errors='replace'),
        'timed_out': timed_out, 'pid': proc.pid, 'terminated': proc.returncode is not None,
    }


class CodingHarnessAdapter(ABC):
    """Unified interface for bounded enterprise coding harness adapters."""

    harness_id: str
    ALLOWED_EXTRA_FLAGS: Mapping[str, str] = MappingProxyType({})

    def __init__(self, *, conn: Any = None, secret_key: str | None = None,
                 executor: Callable[..., dict[str, Any]] | None = None, clock: Callable[[], datetime] | None = None):
        self._conn, self._secret_key, self._executor, self._clock = conn, secret_key, executor, clock

    def _check_capability(self, request: HarnessExecutionRequest) -> dict[str, Any]:
        from runtime.engine_boundary import blocked_reason
        reason = blocked_reason(self.harness_id)
        if reason:
            raise HarnessSecurityError(reason)
        return verify_harness_capability(
            self._conn, request.capability_token, secret_key=self._secret_key,
            expected_org_id=request.organization_id, expected_attempt_id=request.attempt_id,
            required_capability=request.required_capability,
            now=self._clock() if self._clock is not None else None,
        )

    def _prepare_base_handle(self, request: HarnessExecutionRequest) -> SandboxHandle:
        claims = self._check_capability(request)
        validate_timeout_seconds(request.timeout_seconds)
        root, resolved_work = resolve_contained_workspace(request.workspace_root, request.working_dir)
        is_git, snapshot = capture_workspace_snapshot(resolved_work)
        return SandboxHandle(
            harness_id=self.harness_id, organization_id=request.organization_id,
            attempt_id=request.attempt_id, workspace_root=root, working_dir=resolved_work,
            token_id=claims['token_id'], is_git_repo=is_git, baseline_files=snapshot,
            prepared_at=_utc_iso(),
        )

    def _execute_with_argv(self, handle: SandboxHandle, request: HarnessExecutionRequest, argv: tuple[str, ...]) -> HarnessExecutionResult:
        if handle.harness_id != self.harness_id or handle.attempt_id != request.attempt_id:
            raise HarnessSecurityError('SandboxHandle does not match harness or attempt.')
        if handle.organization_id != request.organization_id:
            raise HarnessSecurityError('SandboxHandle organization mismatch.')
        self._check_capability(request)
        timeout = validate_timeout_seconds(request.timeout_seconds)
        env = build_stripped_env(os.environ, allowlist=request.env_allowlist, overrides=request.env_overrides)
        started = time.monotonic()
        outcome = run_bounded_subprocess(
            argv, cwd=handle.working_dir, env=env, timeout_seconds=timeout,
            max_output_bytes=max(1024, min(request.max_output_bytes, 4 * 1024 * 1024)),
            executor=self._executor,
        )
        handle.last_pid, handle.last_exit_code = outcome['pid'], outcome['exit_code']
        handle.timed_out = outcome['timed_out']
        handle.terminated = bool(outcome.get('terminated', True))
        handle.termination_detail = ('process_not_confirmed_terminated' if not handle.terminated
                                     else ('timed_out_killed' if outcome['timed_out'] else 'exited'))
        return HarnessExecutionResult(
            harness_id=self.harness_id, attempt_id=request.attempt_id, exit_code=outcome['exit_code'],
            stdout=outcome['stdout'], stderr=outcome['stderr'], timed_out=outcome['timed_out'],
            duration_ms=int((time.monotonic() - started) * 1000), argv=argv,
            termination=self.verify_termination(handle), patch=self.extract_patch_evidence(handle),
        )

    @abstractmethod
    def prepare_sandbox(self, request: HarnessExecutionRequest) -> SandboxHandle: ...
    @abstractmethod
    def run_edit_step(self, handle: SandboxHandle, request: HarnessExecutionRequest) -> HarnessExecutionResult: ...

    def verify_termination(self, handle: SandboxHandle) -> TerminationReceipt:
        terminated = bool(handle.terminated and handle.last_exit_code is not None)
        return TerminationReceipt(
            harness_id=self.harness_id, attempt_id=handle.attempt_id, terminated=terminated,
            exit_code=handle.last_exit_code, timed_out=handle.timed_out, verified_at=_utc_iso(),
            pid=handle.last_pid, detail=handle.termination_detail if terminated else 'process_not_confirmed_terminated',
        )

    def extract_patch_evidence(self, handle: SandboxHandle) -> PatchEvidence:
        return build_patch_evidence(handle)


class HarnessRegistry:
    """Registry mapping harness IDs (e.g. 'codex_cli', 'cursor_agent') to adapters."""

    def __init__(self) -> None:
        self._adapters: dict[str, CodingHarnessAdapter] = {}

    def register(self, adapter: CodingHarnessAdapter) -> None:
        if not adapter.harness_id:
            raise ValueError('Harness adapter must declare a non-empty harness_id.')
        self._adapters[adapter.harness_id] = adapter

    def get(self, harness_id: str) -> CodingHarnessAdapter:
        if harness_id not in self._adapters:
            raise KeyError(f'Unknown coding harness: {harness_id}.')
        return self._adapters[harness_id]

    def has(self, harness_id: str) -> bool: return harness_id in self._adapters
    def list_ids(self) -> tuple[str, ...]: return tuple(sorted(self._adapters))

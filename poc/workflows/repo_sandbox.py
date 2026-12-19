"""Docker containers for repository workspaces. There is intentionally no host fallback.

Only the cloned worktree is mounted; git metadata and credentials stay on the
host. Containers have no capabilities, a read-only root filesystem, a non-root
user and the workflow's machine-size limits. Without an allowlist they have no
network. With one, they sit on an internal Docker network whose only exit is an
egress proxy (egress_proxy.py) that permits HTTPS to the listed hosts.
Workflow secrets reach the container through the docker CLI's process environment
(`--env NAME`), never through command-line arguments or files.
"""
import logging
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from integrations.tool_definitions import ToolAccessError
from .sandbox_diagnostics import docker_failure

logger = logging.getLogger(__name__)

IMAGE_SETTING = 'PLATFORM_SANDBOX_IMAGE'
PROXY_IMAGE_SETTING = 'PLATFORM_SANDBOX_PROXY_IMAGE'
CONTAINER_WORKDIR = '/workspace/repo'
CONTAINER_NAME = re.compile(r'repo_sbx_[0-9a-f]{24}')
PROXY_NAME = re.compile(r'sbxproxy_[0-9a-f]{24}')
NETWORK_NAME = re.compile(r'sbxnet_[0-9a-f]{24}')
PROXY_PORT = 3128
_DIGEST = re.compile(r'[a-z0-9][a-z0-9._/:-]{0,255}@sha256:[0-9a-f]{64}')
_PROXY_SCRIPT = Path(__file__).resolve().with_name('egress_proxy.py')
# The docker CLI itself needs these; secret names can never shadow them (see workflow_secrets).
_DOCKER_ENV = ('PATH', 'HOME', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_CONFIG', 'DOCKER_CERT_PATH', 'DOCKER_TLS_VERIFY')
_TRANSFER_BLOCK = 64 * 1024


def _pinned(setting, purpose):
    image = os.environ.get(setting, '').strip()
    if not _DIGEST.fullmatch(image):
        raise ToolAccessError(f'Set {setting} to a digest-pinned image (name@sha256:...) before {purpose}.')
    return image


def sandbox_image():
    return _pinned(IMAGE_SETTING, 'running repository workspaces')


def proxy_image():
    """Any digest-pinned image with python3 (for example a pinned python:3.x-slim)."""
    return _pinned(PROXY_IMAGE_SETTING, 'allowing sandbox network access')


def configuration_status():
    """Static authoring diagnostics only; never starts Docker or contacts its daemon."""
    errors = []
    if os.name != 'posix' or shutil.which('docker') is None:
        errors.append('Install Docker on a POSIX host for isolated repository execution.')
    try:
        sandbox_image()
    except ToolAccessError as exc:
        errors.append(str(exc))
    return {'configured': not errors, 'errors': errors, 'verification': 'configuration_only'}


def _docker(args, timeout=60, env=None):
    base = {key: os.environ[key] for key in _DOCKER_ENV if key in os.environ}
    return subprocess.run(['docker', *args], capture_output=True, text=True, timeout=timeout, check=False,
                          env={**base, **(env or {})})


def require_docker():
    if os.name != 'posix' or shutil.which('docker') is None:
        raise ToolAccessError('Repository workspaces require Docker on a POSIX host; no unsandboxed fallback exists.')
    try:
        probe = subprocess.run(['docker', 'info', '--format', '{{.ServerVersion}}'],
                               capture_output=True, timeout=10, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ToolAccessError('Docker did not respond; repository workspaces cannot run.') from exc
    if probe.returncode != 0:
        raise ToolAccessError('The Docker daemon is unavailable; repository workspaces cannot run.')


def _container_user(worktree: Path):
    uid, gid = os.getuid(), os.getgid()
    if uid != 0:
        return f'{uid}:{gid}'
    # Never run sandboxed code as root; hand the worktree to an unprivileged id.
    for path in [worktree, *worktree.rglob('*')]:
        os.lchown(path, 1000, 1000)
    return '1000:1000'


def start_egress(hosts, image: str) -> dict:
    """Internal network plus a proxy container that is the network's only route out."""
    suffix = uuid.uuid4().hex[:24]
    egress = {'network': f'sbxnet_{suffix}', 'proxy': f'sbxproxy_{suffix}', 'hosts': list(hosts)}
    try:
        steps = [
            ['network', 'create', '--internal', egress['network']],
            ['run', '--detach', '--rm', '--name', egress['proxy'], '--network', egress['network'],
             '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--read-only',
             '--pids-limit', '128', '--memory', '256m', '--cpus', '0.5', '--user', '65534:65534',
             '--mount', f'type=bind,source={_PROXY_SCRIPT},target=/proxy/egress_proxy.py,readonly',
             '--entrypoint', 'python3', image, '/proxy/egress_proxy.py', ','.join(hosts)],
            ['network', 'connect', 'bridge', egress['proxy']],
        ]
        for args in steps:
            result = _docker(args, timeout=180)
            if result.returncode != 0:
                diagnostic = docker_failure(result.stderr, result.returncode)
                logger.warning('Sandbox egress setup failed: %s', diagnostic)
                raise ToolAccessError('The sandbox egress proxy could not start. ' + diagnostic)
    except subprocess.TimeoutExpired as exc:
        remove_egress(egress)
        raise ToolAccessError('The sandbox egress proxy did not start in time.') from exc
    except ToolAccessError:
        remove_egress(egress)
        raise
    return egress


def remove_egress(egress):
    if not egress:
        return True
    released = True
    for args, name, pattern in ((['rm', '--force'], egress.get('proxy'), PROXY_NAME),
                                (['network', 'rm'], egress.get('network'), NETWORK_NAME)):
        if pattern.fullmatch(name or ''):
            try:
                released = _docker([*args, name]).returncode == 0 and released
            except Exception as exc:
                released = False
                logger.warning('Sandbox egress cleanup of %s failed: %s', name, type(exc).__name__)
        else:
            released = False
    return released


def start_container(worktree: Path, image: str, size: dict, secrets=None, egress=None, *,
                    read_only=False, name=None, multiple_sources=False, dependency_mount=False) -> str:
    name = name or 'repo_sbx_' + uuid.uuid4().hex[:24]
    if not CONTAINER_NAME.fullmatch(name):
        raise ToolAccessError('Invalid repository container identity.')
    if multiple_sources and (not read_only or secrets or egress):
        raise ToolAccessError('Multiple sources require a read-only sandbox without secrets or egress.')
    if dependency_mount and (not read_only or secrets or egress):
        raise ToolAccessError('Executable dependency storage requires a read-only networkless script sandbox.')
    network = ['--network', egress['network']] if egress else ['--network', 'none']
    proxy = []
    if egress:
        url = f'http://{egress["proxy"]}:{PROXY_PORT}'
        for key in ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy'):
            proxy += ['--env', f'{key}={url}']
    secret_flags = [flag for key in sorted(secrets or {}) for flag in ('--env', key)]  # Values via env only.
    workdir = '/workspace' if multiple_sources else CONTAINER_WORKDIR
    mount = f'type=bind,source={worktree.resolve()},target={workdir}'
    if read_only:
        mount += ',readonly'
    user = _container_user(worktree)
    dependency_flags = []
    if dependency_mount:
        uid, gid = user.split(':')
        dependency_flags = ['--tmpfs',
            f'/tmp/platform-dependencies:rw,exec,nosuid,nodev,size=512m,mode=0700,uid={uid},gid={gid}']
    command = ['run', '--detach', '--rm', '--name', name, *network,
               *(['--pull', 'never', '--log-driver', 'none'] if read_only else []),
               '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
               '--read-only', '--tmpfs', '/tmp:rw,noexec,nosuid,nodev,size=512m', *dependency_flags,
               '--pids-limit', size['pids'], '--memory', size['memory'], '--cpus', size['cpus'],
               '--user', user, '--env', 'HOME=/tmp', *proxy, *secret_flags,
               '--mount', mount,
               '--workdir', workdir, '--entrypoint', 'sleep', image, '3600']
    try:
        result = _docker(command, timeout=180, env=secrets)
    except subprocess.TimeoutExpired as exc:
        if not read_only:
            remove_container(name)
        raise ToolAccessError('The sandbox container did not start in time.') from exc
    if result.returncode != 0:
        diagnostic = docker_failure(result.stderr, result.returncode)
        logger.warning('Sandbox container start failed: %s', diagnostic)
        if not read_only:
            remove_container(name)
        raise ToolAccessError('The sandbox container could not start. ' + diagnostic)
    return name


def capture_container_output(
    name, argv, *, deadline, authorize, max_bytes, stdin_data=None, on_input_complete=None,
):
    """Transfer bounded bytes with periodic current authority checks."""
    import selectors
    import time
    from runtime.processes import terminate_process

    if not CONTAINER_NAME.fullmatch(name or ''):
        raise ToolAccessError('Invalid repository container identity.')
    authorize()
    if time.monotonic() >= deadline:
        raise ToolAccessError('Repository script exceeded its execution deadline.')
    env = {key: os.environ[key] for key in _DOCKER_ENV if key in os.environ}
    flags = ['-i'] if stdin_data is not None else []
    process = subprocess.Popen(['docker', 'exec', *flags, name, *argv],
                               stdin=subprocess.PIPE if flags else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
    process._process_group = True
    try:
        pending_input = memoryview(stdin_data) if stdin_data else None
        captured = bytearray()
        recheck_at = time.monotonic()
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            position = 0
            if process.stdin is not None:
                if pending_input is not None:
                    os.set_blocking(process.stdin.fileno(), False)
                    selector.register(process.stdin, selectors.EVENT_WRITE)
                else:
                    process.stdin.close()
            while time.monotonic() < deadline:
                if time.monotonic() >= recheck_at:
                    authorize()
                    recheck_at = time.monotonic() + 0.1
                wait = max(0, min(deadline, recheck_at) - time.monotonic())
                for key, _ in selector.select(wait):
                    if key.fileobj is process.stdin:
                        try:
                            position += os.write(key.fd, pending_input[position:position + _TRANSFER_BLOCK])
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            raise ToolAccessError('The sandbox stopped receiving its input.') from None
                        if position == len(pending_input):
                            selector.unregister(process.stdin)
                            process.stdin.close()
                            if on_input_complete is not None:
                                on_input_complete()
                        continue
                    data = os.read(process.stdout.fileno(), min(_TRANSFER_BLOCK, max_bytes - len(captured) + 1))
                    if not data:
                        exited = process.wait(timeout=min(1, max(0.01, deadline - time.monotonic())))
                        if exited != 0 or (stdin_data is not None and position != len(stdin_data)):
                            raise ToolAccessError('The sandbox did not return a successful script result.')
                        authorize()
                        return bytes(captured)
                    captured.extend(data)
                    if len(captured) > max_bytes:
                        raise ToolAccessError('The sandbox exceeded its result limit.')
        raise ToolAccessError('Repository script exceeded its execution deadline.')
    except subprocess.TimeoutExpired:
        raise ToolAccessError('Repository script exceeded its execution deadline.') from None
    finally:
        try:
            if process.poll() is None:
                terminate_process(process, timeout=2)
        finally:
            process.stdout.close()
            if process.stdin is not None:
                process.stdin.close()


def require_local_image(image: str):
    """Prove the pinned script image is available before reserving a create."""
    try:
        result = _docker(['image', 'inspect', '--format', '{{.Id}}', image], timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolAccessError('The pinned local script image could not be verified.') from exc
    if result.returncode != 0 or not re.fullmatch(r'sha256:[0-9a-f]{64}', result.stdout.strip()):
        raise ToolAccessError('The pinned local script image could not be verified.')


def remove_container(name: str, *, allow_absence=False):
    if not CONTAINER_NAME.fullmatch(name or ''):
        return False
    try:
        if _docker(['rm', '--force', name]).returncode == 0:
            return True
        if allow_absence:
            result = _docker(['container', 'ls', '--all', '--quiet', '--no-trunc',
                              '--filter', f'name=^/{name}$'], timeout=10)
            return result.returncode == 0 and not result.stdout.strip()
        return False
    except Exception as exc:
        logger.warning('Sandbox container %s cleanup failed: %s', name, type(exc).__name__)
        return False

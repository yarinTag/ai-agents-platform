"""Scoped SDK container plus relay on a private internal Docker network."""
import os
import re
import subprocess
import uuid
from pathlib import Path

from integrations.shared_docker_cleanup import retire_attempt_resources
from workflows.repo_sandbox import _container_user, _docker, require_docker
from workflows.settings import MACHINE_SIZES
from .policy import configured_image

SOURCES = Path(__file__).resolve().parent


class HostedContainers:
    def __init__(self, workspace, socket_directory, token, machine_size, *, writable=False, journal=None):
        self.journal = journal
        suffix = journal.owner_label[:24] if journal is not None else uuid.uuid4().hex[:24]
        self.network = 'sdknet_' + suffix
        self.relay = 'sdkrelay_' + suffix
        self.worker = 'sdkworker_' + suffix
        self.workspace, self.directory, self.token = workspace, socket_directory, token
        self.size = MACHINE_SIZES[machine_size]
        self.image = configured_image()
        self.process = None
        self.worker_id = None
        self.cleanup_confirmed = False
        if writable and workspace.get('mode') != 'write':
            raise ValueError('Hosted write mount requires a broker-authorized editor workspace.')
        self.writable = writable

    def _run(self, args, *, env=None, timeout=60):
        result = _docker(args, timeout=timeout, env=env)
        if result.returncode:
            raise ValueError('Hosted container setup failed. Check Docker and the pinned SDK image.')
        return result.stdout.strip()

    def _create(self, kind, name, command, *, env=None):
        if self.journal is None:
            return self._run(command, env=env)
        labels = self.journal.plan(kind, name)
        prefix = 2 if kind == 'network' else 1
        identity = self._run([*command[:prefix], *labels, *command[prefix:]], env=env)
        self.journal.created(name, identity)
        return identity

    def __enter__(self):
        require_docker()
        try:
            self._create('network', self.network, ['network', 'create', '--internal', self.network])
            uid = f'{os.getuid()}:{os.getgid()}' if os.getuid() else '1000:1000'
            if self.workspace.get('shared_mode'):
                uid = _container_user(Path(self.workspace['worktree']))
            base = ['--pull', 'never', '--network', self.network, '--dns', '127.0.0.1', '--cap-drop', 'ALL',
                    '--security-opt', 'no-new-privileges', '--read-only', '--user', uid,
                    '--tmpfs', '/tmp:rw,nosuid,nodev,size=512m', '--env', 'HOME=/tmp',
                    '--env', 'PYTHONUNBUFFERED=1', '--env', 'PYTHONDONTWRITEBYTECODE=1']
            relay = ['--name', self.relay, *base,
                '--pids-limit', '64', '--memory', '128m', '--cpus', '0.25',
                '--mount', f'type=bind,source={self.directory},target=/broker,readonly',
                '--mount', f'type=bind,source={SOURCES / "relay.py"},target=/app/relay.py,readonly',
                '--entrypoint', 'python3', self.image, '/app/relay.py']
            if self.journal is None:
                self._run(['run', '--detach', '--rm', *relay])
            else:
                relay_id = self._create('container', self.relay, ['create', *relay])
                self._run(['start', relay_id])
            self._run(['exec', self.relay, 'python3', '-c',
                'import socket,time; deadline=time.monotonic()+10\n'
                'while True:\n'
                ' try:\n  s=socket.create_connection(("127.0.0.1",8080),timeout=1); s.close(); break\n'
                ' except OSError:\n  if time.monotonic()>deadline: raise\n  time.sleep(0.1)'])
            # Only a scoped broker capability, never an Anthropic key, crosses into the worker.
            mount = f'type=bind,source={Path(self.workspace["worktree"]).resolve()},target=/workspace/repo'
            if not self.writable:
                mount += ',readonly'
            create = ['create', '--interactive', '--name', self.worker, *base,
                '--pids-limit', self.size['pids'], '--memory', self.size['memory'], '--cpus', self.size['cpus'],
                '--env', 'ANTHROPIC_AUTH_TOKEN=', '--env', 'CLAUDE_CODE_OAUTH_TOKEN=',
                '--env', 'ANTHROPIC_API_KEY', '--env', f'ANTHROPIC_BASE_URL=http://{self.relay}:8080',
                '--env', 'CLAUDE_CONFIG_DIR=/tmp/claude',
                '--env', 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1',
                '--mount', mount,
                '--mount', f'type=bind,source={SOURCES / "worker.py"},target=/app/worker.py,readonly',
                '--mount', f'type=bind,source={SOURCES / "session_wire.py"},target=/app/session_wire.py,readonly',
                '--workdir', '/workspace/repo', '--entrypoint', 'python3', self.image, '/app/worker.py']
            worker_id = self._create('container', self.worker, create, env={'ANTHROPIC_API_KEY': self.token})
            if not re.fullmatch(r'[0-9a-f]{64}', worker_id):
                raise ValueError('Docker did not return an exact hosted worker identity.')
            self.worker_id = worker_id
            env = {key: os.environ[key] for key in ('PATH', 'HOME', 'DOCKER_HOST', 'DOCKER_CONTEXT',
                'DOCKER_CONFIG', 'DOCKER_CERT_PATH', 'DOCKER_TLS_VERIFY') if key in os.environ}
            command = ['docker', 'start', '--attach', '--interactive', worker_id]
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env=env, text=True, bufsize=1, start_new_session=True)
            self.process._process_group = True
            return self.process
        except BaseException:
            self.close()
            raise

    def worker_exit_code(self):
        if self.worker_id is None:
            return None
        state = self._run(['container', 'inspect', '--format', '{{.State.Status}} {{.State.ExitCode}}',
                           self.worker_id], timeout=10).split()
        if len(state) == 2 and state[0] == 'exited' and state[1].isascii() and state[1].isdigit():
            return int(state[1])
        return None

    def close(self):
        # Stop the attach client, then remove the daemon-owned process trees.
        if self.process:
            from runtime.processes import terminate_process
            try:
                terminate_process(self.process, timeout=2)
            except Exception:
                pass
        if self.journal is not None:
            retire_attempt_resources(self.journal)
            if self.process and self.process.poll() is None:
                raise ValueError('Hosted sandbox attach client termination could not be confirmed.')
            self.cleanup_confirmed = True
            return
        for name in (self.worker, self.relay):
            try:
                _docker(['rm', '--force', name], timeout=10)
            except Exception:
                pass
        try:
            _docker(['network', 'rm', self.network], timeout=10)
        except Exception:
            pass
        try:
            remaining = any(self._run(['container', 'ls', '--all', '--quiet', '--filter',
                                       f'name=^/{name}$'], timeout=10)
                            for name in (self.worker, self.relay))
            network = self._run(['network', 'ls', '--quiet', '--filter',
                                 f'name=^{self.network}$'], timeout=10)
        except Exception as exc:
            raise ValueError('Hosted sandbox cleanup could not be confirmed.') from exc
        if remaining or network or (self.process and self.process.poll() is None):
            raise ValueError('Hosted sandbox cleanup could not be confirmed.')
        self.cleanup_confirmed = True

    def __exit__(self, *args):
        self.close()

"""Run saved verification argv using Docker and return observed process evidence."""
import hashlib
import re
import time
from integrations.shared_docker_cleanup import retire_attempt_resources

from .repo_sandbox import _container_user, _docker, require_docker, sandbox_image
from .settings import MACHINE_SIZES


class SharedVerificationCommand:
    def __init__(self, claim, argv, machine_size, deadline, authorize, *, journal,
                 tool_container=False, writable=False):
        self.claim = claim
        self.argv = argv
        self.size = MACHINE_SIZES[machine_size]
        self.deadline = deadline
        self.authorize = authorize
        identity = f'{claim.organization_id}\0{claim.execution_id}\0{claim.generation}\0{claim.attempt}'
        suffix = hashlib.sha256(identity.encode()).hexdigest()[:24]
        self.name = ('repo_sbx_' if tool_container else 'shared_verify_') + suffix
        self.writable = writable
        self.journal = journal
        self.container_id = None
        self.cleanup_confirmed = False

    def _invoke(self, args, timeout=10):
        result = _docker(args, timeout=timeout)
        if result.returncode != 0:
            raise ValueError('The shared verification sandbox rejected a Docker operation.')
        return result.stdout.strip()

    def launch(self):
        require_docker()
        self.authorize()
        mount = f'type=bind,source={self.claim.worktree},target=/workspace/repo'
        if not self.writable:
            mount += ',readonly'
        command = [
            'create', '--pull', 'never', '--name', self.name, '--network', 'none',
            '--log-driver', 'none',
            '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--read-only',
            '--user', _container_user(self.claim.worktree), '--tmpfs', '/tmp:rw,nosuid,nodev,size=512m',
            '--pids-limit', self.size['pids'], '--memory', self.size['memory'], '--cpus', self.size['cpus'],
            '--env', 'HOME=/tmp', '--env', 'PYTHONDONTWRITEBYTECODE=1',
            '--mount', mount, '--workdir', '/workspace/repo', '--entrypoint', self.argv[0],
            sandbox_image(), *self.argv[1:],
        ]
        command[1:1] = self.journal.plan('container', self.name)
        identity = self._invoke(command, timeout=30)
        if not re.fullmatch(r'[0-9a-f]{64}', identity):
            raise ValueError('Docker did not return the exact verifier container identity.')
        self.container_id = identity
        self.journal.created(self.name, identity)
        try:
            self.authorize()
            self._invoke(['start', identity])
        except Exception:
            self.close()
            raise
        return self

    def wait(self):
        try:
            while time.monotonic() < self.deadline:
                self.authorize()
                state = self._invoke(['container', 'inspect', '--format',
                                      '{{.State.Status}} {{.State.ExitCode}}', self.container_id]).split()
                if len(state) == 2 and state[0] == 'exited' and state[1].isascii() and state[1].isdigit():
                    return int(state[1])
                if len(state) != 2 or state[0] not in ('running', 'created'):
                    raise ValueError('The shared verifier entered an unexpected Docker state.')
                time.sleep(0.25)
            raise ValueError('The shared verification command exceeded its timeout.')
        finally:
            self.close()

    def close(self):
        if not self.cleanup_confirmed:
            retire_attempt_resources(self.journal)
            self.cleanup_confirmed = True

    def stopped(self, claim):
        return claim == self.claim and self.cleanup_confirmed

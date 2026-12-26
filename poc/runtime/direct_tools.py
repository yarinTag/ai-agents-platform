"""Explicit tool inventory for the direct worker. No inherited CLI integrations."""
import asyncio
import json
import os
import re
import stat
from contextlib import AsyncExitStack
from pathlib import Path

from .env_hygiene import strip_secrets
from .tool_diff import SNAPSHOT_BYTES, decode_snapshot, preview_path, text_diff


def _snapshot(path):
    try:
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        with os.fdopen(os.open(path, flags), 'rb') as handle:
            if stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return decode_snapshot(handle.read(SNAPSHOT_BYTES + 1))
    except FileNotFoundError:
        return ''
    except OSError:
        pass
    return None


class DirectTools:
    def __init__(self, args):
        self.args = args
        self.stack = AsyncExitStack()
        self.inventory = []
        self.connector = None
        self.root = Path(args.add_dir or os.getcwd()).resolve()
        self.sandbox = None

    async def __aenter__(self):
        try:
            if getattr(self.args, 'connector_only', False):
                from persistence import DatabaseManager
                from .mcp_bridge import MCPBridge
                database = os.environ.get('PLATFORM_CONNECTOR_DB')
                task = os.environ.get('PLATFORM_CONNECTOR_TASK')
                if not database or not task:
                    raise ValueError('Trusted workflow connector context is missing.')
                self.connector = MCPBridge(DatabaseManager(database), task)
                self.inventory = self.connector.inventory()
                return self
            if getattr(self.args, 'sandbox_container', None):
                from .sandbox_tools import SandboxTools
                self.sandbox = SandboxTools(self.args.sandbox_container, self._shell_env(),
                                            getattr(self.args, 'sandbox_redactions', None))
            organization = os.getenv('PLATFORM_PROVIDER_ORGANIZATION')
            local_tools_enabled = not self.args.restricted and self.args.tools != ''
            if organization and self.sandbox is None and local_tools_enabled:
                from .tenant_workspace import tenant_workspace
                tenant_workspace(organization, os.getenv('PLATFORM_PROVIDER_DEPARTMENT'), str(self.root),
                                 shared=not bool(os.getenv('PLATFORM_PROVIDER_DEPARTMENT')))
            config = json.loads(self.args.mcp_config or '{"mcpServers":{}}')
            if config.get('mcpServers'):
                raise ValueError('Unsupported MCP server in direct API runtime.')
            if local_tools_enabled:
                self._add_local_tools()
            return self
        except BaseException:
            await self.stack.aclose()
            raise

    async def __aexit__(self, *exc):
        await self.stack.__aexit__(*exc)

    @staticmethod
    def _shell_env():
        # The shell gets no credentials at all (not even this run's provider key)
        # and no pointer to the shared transcript store or connector context.
        return {k: v for k, v in strip_secrets(os.environ).items()
                if not re.search(r'(SECRET|TOKEN|PASSWORD|API_?KEY|CREDENTIAL)', k, re.IGNORECASE)
                if not k.startswith(('PLATFORM_API_SESSION_', 'PLATFORM_CONNECTOR_', 'PLATFORM_PROVIDER_', 'PLATFORM_MCP_'))}

    def allowed(self):
        return set((self.args.allowedTools or '').split(','))

    def _add_local_tools(self):
        definitions = {
            'Read': ('Read a UTF-8 file inside the workspace.', {'file_path': {'type': 'string'}}, ['file_path']),
            'Write': ('Write a UTF-8 file inside the workspace.', {'file_path': {'type': 'string'}, 'content': {'type': 'string'}}, ['file_path', 'content']),
            'Edit': ('Replace an exact unique string inside a workspace file.', {k: {'type': 'string'} for k in ('file_path', 'old_string', 'new_string')}, ['file_path', 'old_string', 'new_string']),
            'Glob': ('List workspace files matching a glob.', {'pattern': {'type': 'string'}}, ['pattern']),
            'Grep': ('Search text in workspace files using a regular expression.', {'pattern': {'type': 'string'}, 'path': {'type': 'string'}}, ['pattern']),
            'Bash': ('Run a shell command in the assigned workspace.', {'command': {'type': 'string'}, 'timeout': {'type': 'integer'}}, ['command']),
            'AskUserQuestion': ('Ask the supervisor for missing information or permission.', {'question': {'type': 'string'}}, ['question']),
        }
        allowed = self.allowed()
        for name, (description, properties, required) in definitions.items():
            if name == 'Bash' and self.sandbox is None and os.getenv('PLATFORM_PROVIDER_ORGANIZATION'):
                continue  # An allowedTools string is not host process isolation.
            if self.args.allowedTools is not None and name not in allowed:
                continue
            self.inventory.append({'name': name, 'description': description,
                'input_schema': {'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}})

    def path(self, value):
        path = (self.root / value).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError('File access is limited to the assigned workspace.')
        return path

    def can_preview_output(self, name, inputs):
        if name != 'Read':
            return True
        path = preview_path(inputs.get('file_path'))
        if not path:
            return False
        if self.sandbox is not None:
            return True
        try:
            return preview_path(self.path(path).relative_to(self.root).as_posix()) is not None
        except (OSError, ValueError):
            return False

    async def call(self, name, inputs, observe_diff=None, *, observe_output=None):
        if name not in {t['name'] for t in self.inventory}:
            raise ValueError('Tool is not in this run’s authorized inventory.')
        if self.connector is not None:
            return await self.connector.call_direct(name, inputs)
        if name == 'Bash':
            # Same contract as the CLI: an explicit allowedTools entry approves the
            # tool; otherwise only the opt-in permission bypass enables the shell.
            explicitly_allowed = self.args.allowedTools is not None and 'Bash' in self.allowed()
            if not (explicitly_allowed or self.args.dangerously_skip_permissions):
                raise PermissionError('Shell execution requires operator permission.')
        if self.sandbox is not None:
            return await self.sandbox.call(name, inputs, observe_diff, observe_output=observe_output)
        if name == 'Bash':
            env = self._shell_env()
            process = await asyncio.create_subprocess_exec('/bin/sh', '-c', inputs['command'], cwd=self.root,
                env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            try:
                output, _ = await asyncio.wait_for(process.communicate(), min(max(inputs.get('timeout', 120000) / 1000, 1), 600))
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                raise ValueError('Shell command exceeded the time limit.')
            prefix = f'Exit code: {process.returncode}\n'
            text = output.decode(errors='replace')
            if observe_output:
                observe_output(prefix + text)
            return prefix + text[-30000:]
        if name == 'Grep':
            root = self.path(inputs.get('path', '.'))
            pattern = re.compile(inputs['pattern'])
            matches = []
            for file in ([root] if root.is_file() else root.rglob('*')):
                if not file.is_file() or not file.resolve().is_relative_to(self.root) or file.stat().st_size > 1_000_000:
                    continue
                for number, line in enumerate(file.read_text(encoding='utf-8', errors='replace').splitlines(), 1):
                    if pattern.search(line):
                        matches.append(f'{file.relative_to(self.root)}:{number}:{line[:500]}')
                    if len(matches) >= 100:
                        return '\n'.join(matches)
            return '\n'.join(matches)
        if name == 'Glob':
            text = '\n'.join(str(p.relative_to(self.root)) for p in self.root.glob(inputs['pattern'])
                if p.is_file() and p.resolve().is_relative_to(self.root))
            if observe_output:
                observe_output(text)
            return text[:30000]
        path = self.path(inputs['file_path'])
        if name == 'Read':
            if path.stat().st_size > 1_000_000:
                raise ValueError('File exceeds the 1 MB read limit.')
            text = path.read_text(encoding='utf-8')
            if observe_output:
                observe_output(text)
            return text[:30000]
        if name == 'Write':
            display = preview_path(path.relative_to(self.root).as_posix()) if observe_diff else None
            before = _snapshot(path) if display else None
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(inputs['content'], encoding='utf-8')
            if before is not None:
                observe_diff(text_diff(display, before, _snapshot(path)))
            return 'File written.'
        if name == 'Edit':
            display = preview_path(path.relative_to(self.root).as_posix()) if observe_diff else None
            before = _snapshot(path) if display else None
            text = path.read_text(encoding='utf-8')
            if not inputs['old_string'] or text.count(inputs['old_string']) != 1:
                raise ValueError('old_string must match exactly once.')
            path.write_text(text.replace(inputs['old_string'], inputs['new_string'], 1), encoding='utf-8')
            if before is not None:
                observe_diff(text_diff(display, before, _snapshot(path)))
            return 'File edited.'
        raise ValueError('Unsupported local tool.')

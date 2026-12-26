"""Static opt-in assembly for the local SQLite shared-workspace pilot."""
import logging
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys

from storage.shared_workspace import require_shared_workspace_schema

logger = logging.getLogger(__name__)


def configured_shared_workspace(db):
    mode = os.environ.get('PLATFORM_SHARED_WORKSPACE_MODE', 'off').lower()
    if mode == 'off':
        return None
    try:
        if mode not in ('pilot', 'drain'):
            raise ValueError('Shared workspace mode must be off, pilot, or drain.')
        host_id = os.environ.get('PLATFORM_SHARED_WORKSPACE_HOST_ID', '')
        raw_root = os.environ.get('PLATFORM_SHARED_WORKSPACE_ROOT', '')
        if sys.platform != 'linux' or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', host_id):
            raise ValueError('Shared workspaces require Linux and an explicit stable host ID.')
        docker_host = os.environ.get('DOCKER_HOST', '')
        if not docker_host.startswith('unix:///') or os.environ.get('DOCKER_CONTEXT'):
            raise ValueError('Shared workspaces require explicit local DOCKER_HOST and no DOCKER_CONTEXT override.')
        socket = Path(docker_host.removeprefix('unix://'))
        if not socket.is_socket():
            raise ValueError('Shared workspaces require an existing local Docker Unix socket.')
        root = Path(raw_root)
        if not root.is_absolute() or root == Path('/') or root.resolve(strict=True) != root:
            raise ValueError('Configure an existing canonical absolute shared workspace root.')
        info = root.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError('The shared workspace root must be owned by the server user with mode 0700.')
        with db._get_connection() as conn:
            require_shared_workspace_schema(conn)
        from integrations.shared_run_workspace import SharedRunWorkspace
        return SharedRunWorkspace(db, host_id=host_id, root=root, admit_new=mode == 'pilot')
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
        logger.warning('Shared workspace admission disabled: %s', exc if isinstance(exc, ValueError)
                       else 'the private directory or SQLite database is unavailable')
        return None

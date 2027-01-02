"""Bounded byte-preserving publication patches."""
import json
from pathlib import Path
import re
import subprocess
import threading

from .tool_definitions import ToolAccessError


def _publication_patch(workspace, commit):
    """Render the exact committed tree pair without newline conversion or external drivers."""
    from .repo_workspace import _git_env
    from storage.workspace_effects import MAX_PATCH_BYTES
    base = workspace['commit']
    if not all(re.fullmatch(r'[0-9a-f]{40}', value) for value in (base,commit)):
        raise ToolAccessError('Pinned Git objects required.')
    worktree = Path(workspace['worktree'])
    args = ['git',f"--git-dir={workspace['gitdir']}",f'--work-tree={worktree}',
            'diff','--binary','--full-index','--no-color','--no-ext-diff','--no-textconv',
            '--no-renames','--src-prefix=a/','--dst-prefix=b/',base,commit,'--']
    with subprocess.Popen(args,env=_git_env(worktree),stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as process:
        timer = threading.Timer(60,process.kill)
        timer.start()
        try:
            patch = process.stdout.read(MAX_PATCH_BYTES+1)
            if len(patch)>MAX_PATCH_BYTES:
                raise ToolAccessError('The patch is too large to retain. Nothing was published.')
            if process.wait()!=0 or not patch:
                raise ToolAccessError('Unable to retain the exact Git patch.')
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
    if workspace.get('redactions'):
        with open(workspace['redactions']) as handle:
            if any(value.encode() in patch for value in json.load(handle).values() if len(value)>=4):
                raise ToolAccessError('A workflow secret occurs in the patch. Nothing was published.')
    return patch

"""Bounded, redacted text changes for Direct API workspace diagnostics."""
import difflib
import re
from pathlib import PurePosixPath

from .completion_validation import redact_candidate

SNAPSHOT_BYTES = 128 * 1024
_PATCH_BYTES = 32 * 1024
_MAX_LINES = 2000
_PRIVATE_COMPONENT = re.compile(
    r'^(?:\.git|\.env(?:\..*)?|\.ssh|\.aws|\.npmrc|\.pypirc|\.netrc|'
    r'id_(?:rsa|ed25519)(?:\.pub)?|.*\.(?:pem|key|p12|pfx))$', re.IGNORECASE,
)
_PRIVATE_KEY = re.compile(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----')


def preview_path(value):
    """Use only a safe workspace-relative display path for a text preview."""
    if not isinstance(value, str) or not value or len(value) > 240 or any(ord(char) < 32 for char in value):
        return None
    path = PurePosixPath(value.replace('\\', '/'))
    if (path.is_absolute() or not path.parts or ':' in value or '..' in path.parts
            or any(_PRIVATE_COMPONENT.fullmatch(part) for part in path.parts)):
        return None
    return path.as_posix()


def decode_snapshot(data):
    if len(data) > SNAPSHOT_BYTES or b'\0' in data:
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


def text_diff(path, before, after, redact=redact_candidate):
    """Return a unified diff of the observed, redacted text, or omit its body."""
    if before is None or after is None or redact(path) != path:
        return None
    if any(_PRIVATE_KEY.search(value) for value in (before, after)):
        return None
    before_lines, after_lines = (redact(value).splitlines(keepends=True) for value in (before, after))
    if max(len(before_lines), len(after_lines)) > _MAX_LINES or before_lines == after_lines:
        return None

    used = added = removed = 0
    pieces = []
    truncated = False
    for index, line in enumerate(difflib.unified_diff(before_lines, after_lines, 'a/' + path, 'b/' + path)):
        if index >= 2:
            added += line.startswith('+')
            removed += line.startswith('-')
        if not line.endswith('\n'):
            line += '\n\\ No newline at end of file\n'
        size = len(line.encode('utf-8'))
        if truncated or used + size > _PATCH_BYTES:
            truncated = True
        else:
            used += size
            pieces.append(line)
    return {'path': path, 'patch': ''.join(pieces), 'added_lines': added, 'removed_lines': removed,
            'truncated': truncated}

"""Private, provider/agent/tenant-bound conversation transcripts for API resumption."""
import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from contextlib import contextmanager
from .file_lock import file_lease


class DirectSession:
    def __init__(self, provider, model, resume=None, fork=False, ephemeral=False):
        self.ephemeral = ephemeral
        self.provider, self.model = provider, model
        self.scope = os.environ.get('PLATFORM_API_SESSION_SCOPE', '')
        self.id = 'api_' + uuid.uuid4().hex
        self.thread_state = {}
        self.messages = []
        self.usage_calls = []
        self.prior_usage_unknown = False
        self.directory = Path(os.environ.get('PLATFORM_API_SESSION_DIR', '.runtime_sessions'))
        if resume:
            if not re.fullmatch(r'api_[0-9a-f]{32}', resume):
                raise ValueError('The session is not a direct API session. Start a new session.')
            path = self.path(resume)
            try:
                record = json.loads(path.read_text(encoding='utf-8'))
            except UnicodeDecodeError:
                # Older workers wrote transcripts using the host's default encoding.
                record = json.loads(path.read_text())
            if (record['provider'], record['model'], record['scope']) != (provider, model, self.scope):
                raise ValueError('Session provider, model or agent changed. Start a new session.')
            self.messages = record['messages']
            if not fork:
                self.thread_state = record.get("thread_state", {})
                self.id = resume
                self.usage_calls = record.get('usage_calls', [])
                self.prior_usage_unknown = bool(record.get('prior_usage_unknown') or 'usage_calls' not in record)

    def path(self, session_id):
        scope = hashlib.sha256(self.scope.encode()).hexdigest()
        return self.directory / scope / (session_id + '.json')

    def save(self):
        if self.ephemeral:
            return
        path = self.path(self.id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temporary = tempfile.mkstemp(prefix='.', suffix='.tmp', dir=path.parent)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                json.dump({'provider': self.provider, 'model': self.model, 'scope': self.scope,
                    'messages': self.messages, 'usage_calls': self.usage_calls,
                    'thread_state': self.thread_state,
                    'prior_usage_unknown': self.prior_usage_unknown}, stream, ensure_ascii=False)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)


@contextmanager
def session_lease(resume):
    """Serialize resume readers/writers across local processes, before loading history."""
    if not resume:
        yield
        return
    if not re.fullmatch(r'api_[0-9a-f]{32}', resume):
        raise ValueError('Invalid direct API session.')
    scope = hashlib.sha256(os.environ.get('PLATFORM_API_SESSION_SCOPE', '').encode()).hexdigest()
    directory = Path(os.environ.get('PLATFORM_API_SESSION_DIR', '.runtime_sessions')) / scope
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with file_lease(directory / (resume + '.lock')):
        yield

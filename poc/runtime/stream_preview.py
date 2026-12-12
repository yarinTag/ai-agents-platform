"""Bounded display of completed text lines while a Direct API call streams."""
import time
import uuid

from .completion_validation import diagnostic_secret_values, redact_candidate

_DISPLAY_LIMIT = 6000
_BUFFER_LIMIT = 16_000
_MAX_UPDATES = 8


class StreamTextPreview:
    def __init__(self, sandbox, turn, emit):
        self.redact_workspace = sandbox.redact if sandbox is not None else str
        self.turn = turn
        self.emit = emit
        self.id = uuid.uuid4().hex
        self.pending = ''
        self.displayed = ''
        self.last_update = 0.0
        self.updates = 0
        # A snapshot ending at a line boundary must never expose part of a known
        # multi-line secret. In this case only the complete response can be shown.
        workspace_secrets = sandbox.redactions.values() if sandbox is not None else ()
        self.allow_partial = not any('\n' in value or '\r' in value
                                     for value in (*workspace_secrets, *diagnostic_secret_values()))

    def redact(self, value):
        return redact_candidate(self.redact_workspace(value))

    def _show(self, text, *, complete, truncated):
        self.displayed = text
        self.emit({
            'type': 'assistant_preview', 'preview_id': self.id, 'turn': self.turn,
            'text': text, 'complete': complete, 'truncated': truncated,
        })

    def accept(self, delta):
        if not self.allow_partial or self.updates >= _MAX_UPDATES:
            return
        self.pending += delta[:max(0, _BUFFER_LIMIT - len(self.pending))]
        end = self.pending.rfind('\n') + 1
        now = time.monotonic()
        if not end or now - self.last_update < 0.25:
            return
        text = self.redact(self.pending[:end])
        preview = text[:_DISPLAY_LIMIT]
        if preview and preview != self.displayed:
            self._show(preview, complete=False, truncated=len(text) > _DISPLAY_LIMIT)
            self.updates += 1
            self.last_update = now

    def finish(self, text):
        safe = self.redact(text)
        if safe or self.displayed:
            self._show(safe[:_DISPLAY_LIMIT], complete=True, truncated=len(safe) > _DISPLAY_LIMIT)


class StreamReasoningPreview(StreamTextPreview):
    """Use the same bounded redaction for provisional provider-visible reasoning."""

    def _show(self, text, *, complete, truncated):
        self.displayed = text
        self.emit({'type': 'reasoning_summary', 'status': 'streaming', 'preview_id': self.id,
                   'turn': self.turn, 'content': text, 'truncated': truncated})

    def finalize(self, event):
        safe = self.redact(event['content'])
        event = {**event, 'content': safe[:_DISPLAY_LIMIT], 'truncated': len(safe) > _DISPLAY_LIMIT}
        if self.displayed:
            event['preview_id'] = self.id
        return event

"""Bounded private pipe protocol for an exact native SDK transcript."""
import base64
import hashlib
import json
import re

NATIVE_ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
MAX_CONFIG = 200_000
MAX_TRANSCRIPT = 4 * 1024 * 1024
MAX_ENCODED = 4 * ((MAX_TRANSCRIPT + 2) // 3)
CHUNK_BYTES = 32 * 1024
CHUNK_EVENT = 'hosted_checkpoint_chunk'
END_EVENT = 'hosted_checkpoint_end'


def require_session_id(value):
    if not isinstance(value, str) or not NATIVE_ID.fullmatch(value):
        raise ValueError('Invalid native hosted session identity.')
    return value


def validate_transcript(payload, native_id, *, capability=None):
    require_session_id(native_id)
    if (not 0 < len(payload) <= MAX_TRANSCRIPT or not payload.endswith(b'\n')
            or (capability and capability.encode('ascii') in payload)):
        raise ValueError('Hosted transcript was incomplete, oversized or contained a private capability.')
    roles = set()
    try:
        lines = payload.decode('utf-8').split('\n')
        for line in lines[:-1]:
            entry = json.loads(line)
            if (not isinstance(entry, dict) or not isinstance(entry.get('type'), str)
                    or entry.get('sessionId', native_id) != native_id):
                raise ValueError('Hosted transcript entry has an unexpected shape or identity.')
            if (entry['type'] in ('user', 'assistant') and entry.get('sessionId') == native_id
                    and isinstance(entry.get('message'), dict)
                    and entry['message'].get('role') == entry['type']):
                roles.add(entry['type'])
    except (UnicodeError, RecursionError):
        raise ValueError('Hosted transcript is unreadable.') from None
    if roles != {'user', 'assistant'}:
        raise ValueError('Hosted transcript has no complete conversation.')
    return payload


def encode_invocation(config, transcript=None):
    data = json.dumps(config).encode('ascii')
    if len(data) > MAX_CONFIG or (config.get('resume_id') is None) != (transcript is None):
        raise ValueError('Invalid hosted invocation.')
    if transcript is not None:
        validate_transcript(transcript, config['resume_id'])
        return data.decode('ascii') + '\n' + base64.b64encode(transcript).decode('ascii') + '\n'
    return data.decode('ascii') + '\n'


def read_invocation(stream):
    raw = stream.readline(MAX_CONFIG + 2)
    if len(raw) > MAX_CONFIG + 1 or not raw.endswith(b'\n'):
        raise ValueError('Hosted input is too large or incomplete.')
    config = json.loads(raw)
    transcript = None
    if config.get('resume_id') is not None:
        raw = stream.readline(MAX_ENCODED + 2)
        if len(raw) > MAX_ENCODED + 1 or not raw.endswith(b'\n'):
            raise ValueError('Invalid hosted resume input.')
        transcript = validate_transcript(base64.b64decode(raw[:-1], validate=True), config['resume_id'])
    if stream.read(1):
        raise ValueError('Unexpected hosted input.')
    return config, transcript


def checkpoint_frames(payload, native_id):
    validate_transcript(payload, native_id)
    for index, offset in enumerate(range(0, len(payload), CHUNK_BYTES)):
        chunk = base64.b64encode(payload[offset:offset + CHUNK_BYTES]).decode('ascii')
        yield {'type': CHUNK_EVENT, 'index': index, 'data': chunk}
    yield {'type': END_EVENT, 'session_id': native_id, 'size': len(payload),
           'sha256': hashlib.sha256(payload).hexdigest()}


class CheckpointReceiver:
    def __init__(self):
        self._payload = bytearray()
        self._next = 0
        self._sealed = False

    def append(self, event):
        index, encoded = event.get('index'), event.get('data')
        if (self._sealed or type(index) is not int or index != self._next
                or not isinstance(encoded, str) or len(encoded) > 4 * ((CHUNK_BYTES + 2) // 3)):
            raise ValueError('Unexpected hosted checkpoint chunk.')
        chunk = base64.b64decode(encoded, validate=True)
        if (not 0 < len(chunk) <= CHUNK_BYTES or len(self._payload) + len(chunk) > MAX_TRANSCRIPT
                or len(self._payload) != index * CHUNK_BYTES):
            raise ValueError('Hosted checkpoint exceeded its declared format.')
        self._payload.extend(chunk)
        self._next += 1

    def finish(self, event, native_id, capability):
        payload = bytes(self._payload)
        if (self._sealed or event.get('session_id') != native_id or type(event.get('size')) is not int
                or event['size'] != len(payload) or event.get('sha256') != hashlib.sha256(payload).hexdigest()):
            raise ValueError('Hosted checkpoint seal differs from its transcript.')
        self._sealed = True
        return validate_transcript(payload, native_id, capability=capability)

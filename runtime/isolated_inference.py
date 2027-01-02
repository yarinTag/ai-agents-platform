"""Standard-library-only one-shot workload. No provider transport or tools."""
import base64
import hashlib
import json
import os
import re
import socket
import sys

LIMIT = 16 * 1024 * 1024
SOCKET = '/tmp/pilot.sock'


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(ok):
    if not ok:
        raise ValueError('Invalid isolated inference input.')


def decode(data):
    obj = json.loads(data.decode('utf8'))
    require(isinstance(obj, dict) and canonical(obj) == data)
    return obj


def request_for(data):
    require(type(data) is bytes and 0 < len(data) <= LIMIT)
    doc = decode(data)
    require(set(doc) == {'schema_version', 'scope', 'sources', 'base'}
            and type(doc['schema_version']) is int and doc['schema_version'] == 1
            and doc['base'] is None and isinstance(doc['sources'], list) and 2 <= len(doc['sources']) <= 10)
    scope = doc['scope']
    require(set(scope) == {'organization_id', 'attempt_id', 'installation_id', 'initiator_id',
            'agent_id', 'environment_id', 'domain_id', 'base_version', 'config_revision'}
            and type(scope['base_version']) is int and scope['base_version'] == 0
            and type(scope['config_revision']) is int and scope['config_revision'] > 0
            and all(isinstance(v, str) and 0 < len(v) <= 200 for k,v in scope.items()
                    if k not in ('base_version','config_revision')))
    parts = {}
    artifacts = {}
    for item in doc['sources']:
        source = item['source']
        kind = source['classification']
        raw = base64.b64decode(item['content_base64'], validate=True)
        require(kind in ('task','configuration','workflow-output') and kind not in parts
                and isinstance(source['resource_id'], str) and source['resource_id']
                and (kind != 'configuration' or source['resource_id'] == scope['agent_id'])
                and source == dict(resource_id=source['resource_id'], classification=kind,
                                   intended_use='isolated-inference', version=digest(raw))
                and type(item['size']) is int and item == dict(source=source, state_type='opaque-data',
                    trust_level='untrusted', size=len(raw), sha256=digest(raw),
                    content_base64=base64.b64encode(raw).decode('ascii')))
        if kind=='workflow-output':
            key = source['resource_id']
            require(key not in artifacts and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}',key)
                    and 0 < len(raw) <= 262144)
            artifacts[key] = raw.decode('utf8')
        else:
            parts[kind] = raw
    require(set(parts)=={'configuration','task'})
    cfg = decode(parts['configuration'])
    prompt = parts['task'].decode()
    if artifacts:
        bindings = cfg.pop('artifacts',None)
        require(cfg['kind']=='workflow' and isinstance(bindings,dict) and bindings.keys()==artifacts.keys()
                and len(set(bindings.values()))==len(bindings)
                and all(isinstance(v,str) and re.fullmatch('[0-9a-f]{64}',v) for v in bindings.values()))
    require(set(cfg) == {'system_prompt','model','tools','max_output_tokens','kind'}
            and cfg['kind'] in ('task','workflow','playground') and cfg['tools'] == []
            and isinstance(cfg['model'], str) and cfg['model'] and isinstance(cfg['system_prompt'], str)
            and type(cfg['max_output_tokens']) is int and 0 < cfg['max_output_tokens'] <= 65536
            and 0 < len(parts['task']) <= 65536)
    messages = [dict(role='system',content=cfg['system_prompt'])]
    if artifacts:
        messages.append(dict(role='user',content=canonical({'untrusted_workflow_outputs':artifacts}).decode()))
    messages.append(dict(role='user',content=prompt))
    body = canonical(dict(model=cfg['model'], stream=False, max_tokens=cfg['max_output_tokens'],messages=messages))
    notice = canonical(dict(attempt_id=scope['attempt_id'], input_sha256=digest(data),
                            request_sha256=digest(body)))
    return notice, body


def run():
    os.umask(0o077)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(SOCKET)
        listener.listen(1)
        listener.settimeout(300)
        conn, _ = listener.accept()
        with conn, conn.makefile('rb') as reader:
            conn.settimeout(60)
            size = int.from_bytes(reader.read(4), 'big')
            require(0 < size <= LIMIT)
            data = reader.read(size)
            require(len(data) == size)
            notice, _ = request_for(data)
            conn.sendall(notice + b'\n')
            conn.settimeout(300)
            require(reader.read(1) == b'1')


def relay():
    # Via authenticated exec stdin only. Keep the stream open for broker acknowledgment.
    size = sys.stdin.buffer.read(4)
    n = int.from_bytes(size, 'big')
    require(len(size) == 4 and 0 < n <= LIMIT)
    data = sys.stdin.buffer.read(n)
    require(len(data) == n)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(60)
        conn.connect(SOCKET)
        conn.sendall(size + data)
        with conn.makefile('rb') as reader:
            notice = reader.readline(1024)
            require(notice == request_for(data)[0] + b'\n')
            sys.stdout.buffer.write(notice)
            sys.stdout.buffer.flush()
            require(sys.stdin.buffer.read(1) == b'1')
            conn.sendall(b'1')


if __name__ == '__main__':
    try:
        relay()
    except Exception:
        sys.exit(1)

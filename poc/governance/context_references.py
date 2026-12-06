"""Content/scope fingerprints shared by producers and current-consumer policy."""
import hashlib
import json

from .memory_access import field


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def reference(kind, record):
    if kind == 'memory':
        values, identifier = record, record['id']
    else:
        fields = ('run_id', 'agent_id', 'project_id', 'organization_id', 'prompt', 'result', 'status') if kind == 'task' else (
            'id', 'organization_id', 'department_id', 'working_directory')
        values = {key: field(record, key) for key in fields}
        values['status'] = field(values.get('status'), 'value', values.get('status'))
        identifier = field(record, 'run_id' if kind == 'task' else 'id')
    return {'kind': kind, 'id': identifier, 'version': fingerprint(values)}

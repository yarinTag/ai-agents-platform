"""Read references and fail-closed context ports; no backend service imports."""
import hashlib
import json

from governance.memory_access import field


def reference(kind, record):
    if kind == 'memory':
        values = record
        identifier = record['id']
    else:
        fields = ('run_id', 'agent_id', 'project_id', 'organization_id', 'prompt', 'result', 'status') if kind == 'task' else (
            'id', 'organization_id', 'department_id', 'working_directory')
        values = {key: field(record, key) for key in fields}
        values['status'] = field(values.get('status'), 'value', values.get('status'))
        identifier = field(record, 'run_id' if kind == 'task' else 'id')
    digest = hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()
    return {'kind': kind, 'id': identifier, 'version': digest}


class DeniedReads:
    personal = False

    def allows_project(self, project_id):
        return False

    def memory_visible(self, project_id, memory):
        return False

    def allows_reference(self, project_id, source):
        return False


def trusted_access(provider, task_id, agent_id, project_id):
    if provider is None:
        return None  # Historical source-free shared-memory compatibility only.
    try:
        return provider(task_id, agent_id, project_id) or DeniedReads()
    except Exception:
        return DeniedReads()


def memory_rows(db, project_id, access=None):
    if access is None:
        return db.list_project_memories(project_id=project_id)
    if not access.allows_project(project_id):
        return []
    return [row for row in db.list_project_memories(project_id=project_id, include_sourced=access.personal)
            if access.memory_visible(project_id, row)]


def answer_current(access, project_id, answer):
    if access is None:
        return True
    sources = answer.get('read_sources') if isinstance(answer, dict) else getattr(answer, 'read_sources', None)
    return bool(sources and access.allows_project(project_id)
                and all(access.allows_reference(project_id, source) for source in sources))


class SourceAnswer(str):
    def __new__(cls, value, sources):
        answer = super().__new__(cls, value)
        answer.read_sources = sources
        return answer

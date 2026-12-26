"""Shared read policy for task-derived memory, independent of HTTP or inference."""

SOURCE_FIELDS = ('source_task_id', 'source_run_id')


def field(record, key, default=None):
    return record.get(key, default) if isinstance(record, dict) else getattr(record, key, default)


def has_declared_source(memory):
    return any(memory.get(key) is not None for key in SOURCE_FIELDS)


def visible_memory(resources, project_id, memory, *, include_quarantined=False):
    if memory.get('quarantined') and include_quarantined is not True:
        return False
    if memory.get('project_id') != project_id or not resources.allows('project', project_id):
        return False
    for key in SOURCE_FIELDS:
        identifier = memory.get(key)
        if identifier is None:
            continue
        if not isinstance(identifier, str) or not identifier:
            return False
        source = resources.get('task', identifier)
        if (not source or field(source, 'project_id') != project_id
                or not resources.allows('task', identifier)):
            return False
    return True

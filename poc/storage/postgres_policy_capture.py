"""Same-cursor policy ceiling capture, not execution admission or activation."""
from datetime import timezone

from governance.models import PolicyDocument
from .execution_snapshot import json_value


def capture_policies(view, organization_id, department_id):
    if organization_id != view.organization_id or not isinstance(department_id, str) or not department_id:
        raise PermissionError('Exact current PostgreSQL policy scope required.')
    cursor = view.cursor
    if cursor.connection.autocommit:
        raise PermissionError('Transactional PostgreSQL policy capture required.')
    cursor.execute("SELECT current_setting('app.current_org_id',true) AS organization_id")
    if cursor.fetchone()['organization_id'] != organization_id:
        raise PermissionError('Current PostgreSQL policy transaction required.')
    # Governed policy writers acquire organization UPDATE before policy rows;
    # this SHARE also protects absent rows against first-policy insertion.
    if view.row('organizations', organization_id) is None or view.row('departments', department_id) is None:
        raise PermissionError('Current PostgreSQL policy scope unavailable.')
    records = []
    for kind, identifier in (('organization', organization_id), ('department', department_id)):
        cursor.execute('SELECT * FROM capability_policies WHERE organization_id=%s '
                       'AND scope_type=%s AND scope_id=%s FOR SHARE',
                       (organization_id, kind, identifier))
        row = cursor.fetchone()
        if row:
            value = dict(row)
            raw = json_value({'document_json': value.pop('document_json')}, 'document_json', dict)
            value['document'] = PolicyDocument.model_validate(raw).model_dump()
        else:
            value = dict(organization_id=organization_id, scope_type=kind, scope_id=identifier,
                         revision=0, updated_by=None, updated_at=None,
                         document=PolicyDocument().model_dump())
        records.append(value)
    cursor.execute('SELECT clock_timestamp() AS captured_at')
    captured_at = cursor.fetchone()['captured_at']
    if captured_at.tzinfo is None:
        raise PermissionError('Timezone-aware PostgreSQL policy clock required.')
    return dict(organization_id=organization_id, department_id=department_id,
                captured_at=captured_at.astimezone(timezone.utc).isoformat(), policies=records)

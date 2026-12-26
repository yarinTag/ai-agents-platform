"""Cursor-bound inspection of migrated department spend and unresolved reservations."""
import re

from .configuration_snapshot import MigrationConflict, digest
from .execution_snapshot import json_value
from .hosted_budget import micros, unbooked_micros


def project_department_budget(cursor, org, department_id, period):
    """Match live monetary accounting within one explicit archived billing period."""
    if not isinstance(period, str) or not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', period):
        raise ValueError('An explicit YYYY-MM billing period is required.')
    month = period + '%'
    cursor.execute('SELECT monthly_budget_usd FROM departments WHERE organization_id=%s AND id=%s FOR SHARE',
                   (org, department_id))
    department = cursor.fetchone()
    if not department:
        raise PermissionError('Current department budget is unavailable.')
    cursor.execute('''SELECT COALESCE(SUM(total_cost_usd),0) AS total,MIN(total_cost_usd) AS minimum FROM workflow_executions
        WHERE organization_id=%s AND department_id=%s AND created_at LIKE %s''', (org, department_id, month))
    workflow = cursor.fetchone()
    cursor.execute('''SELECT COALESCE(SUM(cost_usd),0) AS total,MIN(cost_usd) AS minimum FROM workflow_builder_jobs
        WHERE organization_id=%s AND department_id=%s AND created_at LIKE %s AND cost_source='API_KEY' ''',
        (org, department_id, month))
    builder = cursor.fetchone()
    if any(row['minimum'] is not None and row['minimum'] < 0 for row in (workflow, builder)):
        raise MigrationConflict('Archived department includes a negative recorded cost.')
    cursor.execute('''SELECT r.id,r.execution_id,r.state,r.reserved_micros,r.charged_micros,
        e.total_cost_usd AS booked,e.created_at AS execution_created
        FROM hosted_model_requests r LEFT JOIN workflow_executions e ON e.organization_id=r.organization_id
            AND e.id=r.execution_id AND e.department_id=r.department_id
        WHERE r.organization_id=%s AND r.department_id=%s AND r.created_at LIKE %s
        ORDER BY r.id LIMIT 100001''', (org, department_id, month))
    requests = cursor.fetchall()
    if len(requests) > 100000:
        raise MigrationConflict('Archived budget period exceeds the reviewed record bound.')
    keys = {digest([row['id']]): row for row in requests}
    cursor.execute('''SELECT h.record_key,h.reasons_json FROM operational_recovery_holds h
        JOIN configuration_migration_runs m ON m.organization_id=h.organization_id
            AND m.source_sha256=h.source_sha256 AND m.format_version=5
        WHERE h.organization_id=%s AND h.source_table='hosted_model_requests'
          AND h.replay_allowed=FALSE AND h.record_key=ANY(%s) FOR SHARE OF h,m''', (org, list(keys)))
    holds = {row['record_key']: json_value(row, 'reasons_json', list) for row in cursor.fetchall()}
    reserved, grouped = 0, {}
    for key, row in keys.items():
        if row['state'] not in ('RESERVED', 'SETTLED', 'UNKNOWN') or row['reserved_micros'] < 0:
            raise MigrationConflict('Invalid archived model reservation.')
        expected = ['ARCHIVE_ONLY', 'RETAIN_UNRESOLVED_BUDGET_RESERVATION'] if row['state'] in ('RESERVED', 'UNKNOWN') else [
            'ARCHIVE_ONLY', 'CURRENT_AUTHORITY_REVALIDATION_REQUIRED']
        if holds.get(key) != expected:
            raise MigrationConflict('Imported model reservation hold is missing or changed.')
        if row['state'] in ('RESERVED', 'UNKNOWN'):
            reserved += row['reserved_micros']
        charge = row['charged_micros']
        if (charge is not None and charge < 0) or (row['state'] == 'SETTLED' and charge is None):
            raise MigrationConflict('Invalid archived model charge.')
        group = grouped.setdefault(row['execution_id'], {'ledger': 0, 'booked': row['booked'] or 0,
                                                         'execution_created': row['execution_created']})
        group['ledger'] += charge or 0
    booked = micros(float(workflow['total']) + float(builder['total']) + unbooked_micros(grouped.values(), month) / 1_000_000)
    limit = micros(department['monthly_budget_usd'] if department['monthly_budget_usd'] is not None else 100)
    return {'period': period, 'monthly_budget_micros': limit, 'booked_micros': booked,
            'reserved_micros': reserved, 'remaining_micros': max(0, limit - booked - reserved),
            'archive_only': True, 'replay_allowed': False, 'non_executable': True}

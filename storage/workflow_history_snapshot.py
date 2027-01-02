"""Exact P0–P3 workflow evidence, with immutable archive-only recovery holds."""
from collections import defaultdict
from dataclasses import dataclass
import re

from workflows.evaluation_rubric import EvaluationRubric, JudgeScores
from workflows.resource_locks import parse_lock_policy
from . import operational_migration_spec as base_spec
from . import operational_snapshot as base
from . import workflow_history_spec as spec
from .agent_snapshot import optional_json
from .configuration_snapshot import MigrationConflict, canonical, digest, extract_rows, extract_rows_on_connection, validate_inventory
from .execution_snapshot import json_value
from .operational_source_ownership import check_scoped, validate_source_ownership as validate_base_source


def _sha(value, length=64):
    return isinstance(value, str) and re.fullmatch(r'[a-f0-9]{%d}' % length, value) is not None


def _by(rows, table, key='id'):
    return {row[key]: row for row in rows[table]}


def _require(condition, message):
    if not condition:
        raise MigrationConflict(message)


def _pinned(revisions, row, org, workflow_id):
    snapshot = revisions.get((workflow_id, row['workflow_revision']))
    _require(snapshot is not None, 'Workflow evidence has no exact recorded revision.')
    _require(snapshot['organization_id'] == org and snapshot['department_id'] == row['department_id'],
             'Workflow evidence and pinned revision differ in scope.')
    return snapshot


def _execution(row, executions, *, trigger=None):
    execution = executions[row['execution_id']]
    _require(execution['department_id'] == row['department_id'] and
             ('workflow_id' not in row or execution['workflow_id'] == row['workflow_id']) and
             (trigger is None or execution['trigger_type'] == trigger),
             'Workflow evidence belongs to another execution scope.')
    return execution


def _validate_dispatch(rows, org, executions, revisions):
    for row in rows['workflow_schedules']:
        pinned = _pinned(revisions, row, org, row['workflow_id'])
        _require(pinned['cron_expression'] == row['expression'], 'Schedule differs from its saved expression.')
        _require(row['last_status'] in (None, 'QUEUED', 'BLOCKED', 'SKIPPED_BUSY', 'SKIPPED_DUPLICATE'),
                 'Invalid archived schedule state.')
    for row in rows['workflow_schedule_deliveries']:
        execution = _execution(row, executions, trigger='CRON')
        _pinned(revisions, row, org, row['workflow_id'])
        _require(json_value(execution, 'trigger_payload', dict) == {'scheduled_at': row['scheduled_at']},
                 'Scheduled delivery differs from its recorded occurrence.')
    for row in rows['workflow_resource_locks']:
        _execution(row, executions)
        _require(_sha(row['resource_key']) and row['paused_clean'] in (0, 1) and
                 (row['pre_dispatch_until'] is None or row['pre_dispatch_until'] > 0),
                 'Invalid archived resource owner.')
    for row in rows['workflow_webhook_dispatches']:
        execution = _execution(row, executions, trigger='WEBHOOK')
        pinned = _pinned(revisions, row, org, row['workflow_id'])
        try:
            policy = parse_lock_policy(json_value(pinned, 'definition_json', dict))
            matches = policy is not None and policy.resource_key(json_value(execution, 'trigger_payload', dict)) == row['resource_key']
        except ValueError:
            matches = False
        _require(matches and row['ready_at'] >= 0 and (row['next_offer_at'] is None or row['next_offer_at'] >= 0),
                 'Archived webhook differs from its pinned resource or readiness.')


def _validate_sessions(rows, org, executions, revisions):
    owners = _by(rows, 'workflow_agent_sessions')
    steps = {(row['execution_id'], row['step_key'], row['task_run_id']) for row in rows['workflow_step_runs']}
    active_threads = set()
    for row in owners.values():
        execution = _execution(row, executions)
        _pinned(revisions, row, org, execution['workflow_id'])
        _require((row['execution_id'], row['step_key'], row['task_id']) in steps and
                 row['provider'] in ('slack', 'github') and 1 <= row['max_turns'] <= 32 and
                 0 <= row['turns'] <= row['max_turns'] and 0 <= row['opened_at'] < row['expires_at'],
                 'Invalid archived interactive execution or turn scope.')
        _require(row['state'] in ('WAITING', 'RESUMING', 'DONE_REQUESTED', 'CLOSED', 'REVOKED', 'EXPIRED'),
                 'Invalid archived interactive session state.')
        if row['state'] in ('WAITING', 'RESUMING', 'DONE_REQUESTED'):
            identity = tuple(row[key] for key in ('connector_id', 'account', 'channel_id', 'thread_id'))
            _require(identity not in active_threads, 'Multiple active archived owners of an interactive thread.')
            active_threads.add(identity)
    for row in rows['workflow_agent_session_inputs']:
        owner = owners[row['session_owner_id']]
        _require(row['sender_id'] == owner['initiator_id'] and row['sequence'] > 0 and
                 row['received_at'] >= 0 and row['kind'] in ('MESSAGE', 'DONE') and
                 row['state'] in ('QUEUED', 'CLAIMED', 'CONSUMED', 'REJECTED') and
                 (row['text'] is None or len(row['text']) <= 2048) and
                 (row['state'] != 'CLAIMED' or bool(row['claim_token'])),
                 'Invalid archived interactive input identity or state.')
    for row in rows['workflow_agent_session_checkpoints']:
        owner = owners[row['owner_id']]
        checkpoint = json_value(row, 'checkpoint_json', dict)
        for field in ('execution_id', 'organization_id', 'department_id', 'workflow_revision'):
            _require(field not in checkpoint or checkpoint[field] == owner[field], 'Archived checkpoint scope differs from its owner.')
        _require(row['pause_clean'] in (0, 1) and row['resumed'] in (0, 1) and
                 min(row['input_tokens'], row['output_tokens'], row['cost_usd']) >= 0,
                 'Invalid archived interactive checkpoint accounting.')
    for row in rows['workflow_agent_turns']:
        _require(row['turn'] >= 0 and row['created_at'] >= 0 and
                 (row['finished_at'] is None or row['finished_at'] >= row['created_at']),
                 'Invalid archived interactive turn.')
        optional_json(row, 'source_json', dict)


def _validate_impact(rows):
    merges = set()
    for row in rows['workflow_pr_impact_events']:
        _require(row['state'] in ('OPEN', 'CLOSED', 'MERGED', 'REVIEW_COMMENT') and
                 row['pull_number'] > 0 and row['pull_id'] > 0 and 0 < row['opened_at'] <= row['occurred_at'] and
                 _sha(row['head_sha'], 40) and ((row['state'] == 'MERGED') == (row['merge_sha'] is not None)) and
                 (row['merge_sha'] is None or _sha(row['merge_sha'], 40)), 'Invalid archived PR lifecycle observation.')
        if row['state'] == 'MERGED':
            merges.add(tuple(row[key] for key in ('connector_id', 'installation_id', 'repository_id', 'pull_id', 'merge_sha')))
    for row in rows['workflow_pr_impact_reverts']:
        identity = tuple(row[key] for key in ('connector_id', 'installation_id', 'repository_id', 'pull_id', 'merge_sha'))
        _require(identity in merges and _sha(row['revert_sha'], 40) and _sha(row['observed_tip'], 40) and
                 row['observed_at'] >= 0, 'Archived revert has no exact original merge observation.')
    for row in rows['workflow_pr_impact_scans']:
        _require(row['next_scan_at'] >= 0 and ((row['lease_token'] is None and row['lease_until'] == 0) or
                 (bool(row['lease_token']) and row['lease_until'] > 0)), 'Invalid archived impact scan lease.')


def _validate_evaluations(rows, org, executions, revisions):
    pins = _by(rows, 'workflow_evaluation_run_revisions', 'execution_id')
    rubrics = {}
    for row in pins.values():
        execution = _execution(row, executions)
        pinned = _pinned(revisions, row, org, row['workflow_id'])
        try:
            rubric = EvaluationRubric.model_validate(json_value(pinned, 'definition_json', dict)['settings']['online_evaluation'])
        except (ValueError, KeyError, TypeError):
            raise MigrationConflict('Archived evaluation lacks its saved rubric.') from None
        _require(rubric.digest == row['rubric_sha256'] and execution['trigger_type'] != 'PLAYGROUND',
                 'Archived evaluation rubric or execution differs from its pin.')
        rubrics[row['execution_id']] = rubric
    for row in rows['workflow_online_evaluations']:
        pin = pins[row['execution_id']]
        _require(all(row[key] == pin[key] for key in ('organization_id', 'workflow_id', 'department_id',
                                                     'workflow_revision', 'rubric_sha256')) and _sha(row['evidence_sha256']),
                 'Archived judge result differs from the pinned run.')
        _require(row['state'] in ('RUNNING', 'SCORED', 'FAILED') and row['created_at'] >= 0 and
                 (row['finished_at'] is None or row['finished_at'] >= row['created_at']) and
                 ((row['state'] == 'SCORED') == (row['score'] is not None and row['scores_json'] is not None)),
                 'Invalid archived judge state.')
        if row['state'] == 'SCORED':
            scores = json_value(row, 'scores_json', dict)
            try:
                score, exact = JudgeScores.model_validate({'scores': [{'id': key, 'score': value}
                    for key, value in scores.items()]}).weighted_score(rubrics[row['execution_id']])
            except ValueError:
                raise MigrationConflict('Invalid archived judge criterion scores.') from None
            _require(score == row['score'] and exact == scores, 'Archived weighted judge score is inconsistent.')
    for row in rows['workflow_evaluation_jobs']:
        _require(row['state'] in ('QUEUED', 'LEASED', 'DONE', 'SKIPPED') and row['next_attempt_at'] >= 0 and
                 ((row['state'] == 'LEASED') == (row['token'] is not None and row['lease_until'] > 0)),
                 'Invalid archived evaluation lease.')


def _validate_tool_outputs(rows):
    tasks = _by(rows, 'task_runs', 'run_id')
    sizes = defaultdict(int)
    for row in rows['task_tool_outputs']:
        content = row['content']
        sizes[row['task_id']] += len(content)
        _require(tasks[row['task_id']]['created_at'] == row['task_created_at'] and
                 bool(row['call_id']) and row['truncated'] in (0, 1) and
                 0 < len(content) <= 262144 and sizes[row['task_id']] <= 1048576,
                 'Archived task tool output exceeds its identity or size boundary.')
        try:
            content.decode('utf-8')
        except UnicodeError:
            raise MigrationConflict('Invalid archived tool output encoding.') from None


def validate_rows(org, rows):
    validate_inventory(org, rows, spec.TABLES, spec.REFERENCES, spec.REQUIRED, spec.UNIQUES)
    base.validate_rows(org, {table.name: rows[table.name] for table in base_spec.TABLES})
    executions = _by(rows, 'workflow_executions')
    revisions = {(row['workflow_id'], row['revision']): json_value(row, 'snapshot_json', dict) for row in rows['workflow_revisions']}
    _validate_dispatch(rows, org, executions, revisions)
    _validate_sessions(rows, org, executions, revisions)
    _validate_impact(rows)
    _validate_evaluations(rows, org, executions, revisions)
    _validate_tool_outputs(rows)
    canonical(rows)


def validate_source_ownership(connection, org, rows, *, domain_report=None):
    from .domain_history_archive import ORDER, capture
    domains = capture(connection, org)
    if domain_report is not None and any(domains.values()):
        domain_report.update(sha256=digest(domains), counts={k: len(v) for k, v in domains.items()},
                             disposition='separate_archive_at_activation')
    validate_base_source(connection, org, rows,
                         covered_tables={table.name for table in spec.ADDITIONAL_TABLES} | set(ORDER))
    references = defaultdict(set)
    for table, column, parent in (
        ('workflow_schedules', 'principal_id', 'users'), ('workflow_schedule_deliveries', 'principal_id', 'users'),
        ('workflow_agent_sessions', 'initiator_id', 'users'), ('workflow_agent_sessions', 'connector_id', 'mcp_connectors'),
        ('workflow_agent_session_inputs', 'sender_id', 'users'), ('workflow_agent_session_inputs', 'source_event_id', 'channel_ingress_events'),
        ('workflow_online_evaluations', 'requested_by', 'users'), ('workflow_evaluation_jobs', 'initiator_id', 'users'),
    ):
        references[parent].update(row[column] for row in rows[table])
    references['channel_bindings'].update(row['binding_id'] for row in rows['workflow_agent_sessions'] if row['provider'] == 'slack')
    for row in rows['workflow_agent_turns']:
        source = optional_json(row, 'source_json', dict) or {}
        for key, parent in (('initiator_id', 'users'), ('connector_id', 'mcp_connectors')):
            if key in source:
                references[parent].add(source[key])
        if source.get('provider') == 'slack' and 'binding_id' in source:
            references['channel_bindings'].add(source['binding_id'])
    for parent, identities in references.items():
        check_scoped(connection, org, parent, 'id', identities)


_RECORD_REASONS = {
    'workflow_schedules': 'REISSUE_SCHEDULE_OR_DELIVERY',
    'workflow_schedule_deliveries': 'DO_NOT_DISPATCH_IMPORTED_WORKFLOW',
    'workflow_resource_locks': 'RESOURCE_OWNER_REQUIRES_RECONCILIATION',
    'workflow_webhook_dispatches': 'DO_NOT_DISPATCH_IMPORTED_WORKFLOW',
    'workflow_agent_sessions': 'RUNTIME_SESSION_NOT_RESUMABLE',
    'workflow_agent_session_inputs': 'DO_NOT_REPLAY_IMPORTED_SESSION_INPUT',
    'workflow_agent_session_checkpoints': 'RUNTIME_SESSION_NOT_RESUMABLE',
    'workflow_agent_turns': 'RUNTIME_SESSION_NOT_RESUMABLE',
    'workflow_pr_impact_scans': 'DO_NOT_RESUME_IMPORTED_SCAN_LEASE',
    'workflow_evaluation_run_revisions': 'CURRENT_RUBRIC_REVALIDATION_REQUIRED',
    'workflow_online_evaluations': 'DO_NOT_DISPATCH_IMPORTED_JUDGE',
    'workflow_evaluation_jobs': 'DO_NOT_DISPATCH_IMPORTED_JUDGE',
    'task_tool_outputs': 'CURRENT_TASK_SCOPE_REVALIDATION_REQUIRED',
}


def record_hold_reasons(table):
    return sorted({'ARCHIVE_ONLY', 'CURRENT_AUTHORITY_REVALIDATION_REQUIRED',
                   _RECORD_REASONS.get(table, 'CURRENT_AUTHORITY_REVALIDATION_REQUIRED')})


def recovery_holds(rows):
    result = base.recovery_holds(rows)
    for table in spec.ADDITIONAL_TABLES:
        for row in rows[table.name]:
            key = digest([row[column] for column in table.keys])
            result[table.name, key] = record_hold_reasons(table.name)
    return result


def snapshot_digest(org, rows):
    return digest({'format_version': 5, 'organization_id': org, 'rows': rows})


@dataclass(frozen=True)
class WorkflowHistorySnapshot(base.OperationalSnapshot):
    domain_report: dict | None = None

    def report(self):
        return {**super().report(), 'format_version': 5, 'scope': 'workflow_capability_history',
                **({'agent_domain_archive': self.domain_report} if self.domain_report else {}),
                'held_operational_records': len(recovery_holds(self.rows))}


def extract_workflow_history(source_path, organization_id, *, max_rows=100000):
    report = {}
    def validate(connection, org, rows):
        validate_source_ownership(connection, org, rows, domain_report=report)
    rows = extract_rows(source_path, organization_id, tables=spec.TABLES, max_rows=max_rows,
                        source_validator=validate)
    validate_rows(organization_id, rows)
    return WorkflowHistorySnapshot(organization_id, rows, snapshot_digest(organization_id, rows), report or None)


def workflow_history_on_connection(connection, organization_id, *, max_rows=100000):
    rows = extract_rows_on_connection(connection, organization_id, tables=spec.TABLES, max_rows=max_rows,
                                     source_validator=validate_source_ownership)
    validate_rows(organization_id, rows)
    return WorkflowHistorySnapshot(organization_id, rows, snapshot_digest(organization_id, rows))

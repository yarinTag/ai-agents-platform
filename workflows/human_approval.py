"""Terminal durable workflow approval gates; no blocked worker or model-held authority."""
import json
import time
import uuid
from datetime import datetime, timedelta
from integrations.tool_definitions import ToolAccessError
from .approval_config import approval_configuration, public_url, validate_gates


def preflight(db, execution, workflow, definition):
    validate_gates(definition)
    from integrations.tool_scopes import prepare_scope
    from integrations.pr_approval_policy import authorize_subject
    for step in definition.steps:
        config = approval_configuration(step)
        if not config:
            continue
        source = next(item for item in definition.steps if item.key == config.source_step)
        if config.kind == 'pull_requests' and source.params.get('open_pr_source'):
            # Delivery and merge authority are checked only once there are subjects.
            continue
        if config.channel_binding_id:
            from storage.channel_approval_delivery import destination
            with db._get_connection() as conn:
                binding, _, _, _ = destination(conn, {
                    'binding_id': config.channel_binding_id, 'organization_id': workflow.organization_id,
                    'department_id': workflow.department_id,
                })
            if (binding['connector_id'], binding['channel_id']) != (config.connector_id, config.channel_id):
                raise ToolAccessError('Interactive approval binding does not match the declared destination.')
        else:
            public_url()
        if config.kind != 'pull_requests':
            continue
        scope = prepare_scope(db, None, execution.id, source, persist=False)
        reviews = [entry for entry in (scope or {}).get('entries', []) if entry['operation'] == 'get_pull_request_review']
        if not reviews:
            raise ToolAccessError('PR approval requires get_pull_request_review in the explicit source step tool scope.')
        for entry in reviews:
            for repository in entry['repositories']:
                authorize_subject(db, {'execution_id': execution.id, 'organization_id': workflow.organization_id,
                    'department_id': workflow.department_id, 'workflow_revision': workflow.revision},
                    {'repository': repository, 'agent_id': source.agent_id, 'connector_id': entry['connector_id'],
                     'tool_id': entry['tool_id']}, config.merge_after_approval)


def start_gate(db, step, task, step_record_id, execution_id, outputs):
    from integrations.tool_executor import WorkflowToolExecutor
    from integrations.pr_approval_policy import pinned_subjects, authorize_subject
    config = approval_configuration(step)
    execution = db.get_workflow_execution(execution_id)
    workflow = db.get_workflow(execution.workflow_id)
    report = outputs.get(config.source_step)
    if not isinstance(report, str) or not report.strip() or len(report) > 50000:
        raise ToolAccessError('Human approval requires a nonempty source report of at most 50,000 characters.')
    subjects = pinned_subjects(db, execution_id, config.source_step, allow_approval_only=True) if config.kind == 'pull_requests' else []
    batch_findings = None
    if config.kind == 'pull_requests':
        from .parser import WorkflowParser
        definition = WorkflowParser.from_dict(json.loads(workflow.definition_json))
        source = next(item for item in definition.steps if item.key == config.source_step)
        if source.params.get('open_pr_source'):
            from .pull_request_batch import ReviewReport
            try:
                assessment = ReviewReport.parse_output(report)
            except ValueError:
                raise ToolAccessError('PR review did not return a valid eligibility report.') from None
            eligible = set(assessment.eligible_pull_numbers)
            subjects = [subject for subject in subjects if subject['pull_number'] in eligible]
            excerpts = {item.pull_number: item.findings for item in assessment.per_pull_findings}
            subjects = [dict(subject, review_findings=excerpts[subject['pull_number']])
                        if subject['pull_number'] in excerpts else subject for subject in subjects]
            report = assessment.findings
            batch_findings = report
    if config.kind == 'pull_requests' and not subjects:
        task.result = 'No reviewed PR has complete, merge-ready evidence. No approval requested and nothing merged.'
        if batch_findings:
            task.result = f'{batch_findings}\n\n{task.result}'
        return False
    from integrations.tool_scopes import prepare_scope
    prepare_scope(db, task.run_id, execution_id, step)
    dashboard = public_url() if not config.channel_binding_id else None
    now = datetime.now()
    identifier = 'wfa_' + uuid.uuid4().hex
    approval = {'execution_id': execution_id, 'organization_id': workflow.organization_id,
                'department_id': workflow.department_id, 'workflow_revision': workflow.revision}
    for subject in subjects:
        authorize_subject(db, approval, subject, config.merge_after_approval)
    remaining = subjects[1:] if config.merge_after_approval else []
    if remaining:
        subjects = subjects[:1]
        first = subjects[0]
        report = (f"Approval covers {first['repository']} #{first['pull_number']} only. "
                  f"{len(remaining)} more PR(s) will be checked separately.\n\n{report}")
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute("SELECT 1 FROM workflow_executions WHERE id=? AND status='RUNNING'",
                            (execution_id,)).fetchone():
            raise ToolAccessError('Workflow stopped before approval registration.')
        conn.execute('''INSERT INTO workflow_approvals
            (id,execution_id,step_run_id,task_id,organization_id,department_id,workflow_revision,
             status,config_json,subjects_json,report,created_at,expires_at,remaining_json)
            VALUES (?,?,?,?,?,?,?,'NOTIFYING',?,?,?,?,?,?)''',
            (identifier, execution_id, step_record_id, task.run_id, workflow.organization_id, workflow.department_id,
             workflow.revision, config.model_dump_json(), json.dumps(subjects), report,
             now.isoformat(), (now + timedelta(hours=config.expires_hours)).isoformat(), json.dumps(remaining)))
        if config.channel_binding_id:
            from storage.channel_approval_delivery import destination
            binding, _, _, _ = destination(conn, {
                'binding_id': config.channel_binding_id, 'organization_id': workflow.organization_id,
                'department_id': workflow.department_id,
            })
            if (binding['connector_id'], binding['channel_id']) != (config.connector_id, config.channel_id):
                raise ToolAccessError('Interactive approval binding does not match the declared destination.')
            from storage.channel_approval_delivery import enqueue
            enqueue(conn, identifier, config.channel_binding_id)
            conn.execute("UPDATE workflow_approvals SET status='PENDING' WHERE id=?", (identifier,))
    if config.channel_binding_id:
        task.result = f'Waiting for authenticated human approval: {identifier}.'
        return True
    link = f'{dashboard}/workflows/{workflow.id}/logs?execution={execution_id}'
    text = ('Human approval required. Sign in to review and approve or reject. '
            + ('Approval authorizes SHA-pinned PR merges after fresh checks.\n' if config.merge_after_approval else 'No merge is authorized.\n')
            + link + '\n\n' + report)
    executor = WorkflowToolExecutor(db, task.run_id)
    entries = list(executor.entries.values())
    if len(entries) != 1 or entries[0]['channels'] != [config.channel_id]:
        raise ToolAccessError('Approval notification requires exactly one governed channel destination.')
    try:
        executor.call(entries[0]['name'], {'channel_id': config.channel_id, 'text': text})
        executor.verify_completion()
    except Exception:
        with db._get_connection() as conn:
            conn.execute("UPDATE workflow_approvals SET status='FAILED',error='Approval notification failed; no retry or merge assumed.' WHERE id=?", (identifier,))
        raise
    with db._get_connection() as conn:
        conn.execute("UPDATE workflow_approvals SET status='PENDING' WHERE id=? AND status='NOTIFYING'", (identifier,))
    task.result = f'Waiting for authenticated human approval: {identifier}. No merge has occurred.'
    return True


def finish(db, approval, status, error=None, receipts=None, next_review=None, *, advance_claim=None):
    """Resolve this decision and atomically queue its successor or finish the run."""
    from .pr_approval_sequence import enqueue_next, run_receipts

    now = datetime.now().isoformat()
    state = 'COMPLETED' if status == 'APPROVED' and not error else 'FAILED'
    remaining = json.loads(approval.get('remaining_json', '[]'))
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        current = conn.execute('SELECT status,advance_pending,advance_claim_until FROM workflow_approvals WHERE id=?', (approval['id'],)).fetchone()
        if not current or current['status'] not in ('RESOLVING', 'EXPIRING'):
            return
        if current['advance_pending'] and (advance_claim is None or current['advance_claim_until'] != advance_claim
                                           or advance_claim <= int(time.time())):
            return
        live = conn.execute('SELECT status FROM workflow_executions WHERE id=?', (approval['execution_id'],)).fetchone()
        if not live or live['status'] != 'WAITING_APPROVAL':
            conn.execute("UPDATE workflow_approvals SET status='FAILED',error=?,receipts_json=?,resolved_at=?,advance_pending=0,advance_claim_until=NULL WHERE id=?",
                ('The execution stopped; recorded external receipts require inspection.', json.dumps(receipts or []), now, approval['id']))
            return
        conn.execute('''UPDATE workflow_approvals SET status=?,error=?,receipts_json=?,resolved_at=?,advance_pending=0,advance_claim_until=NULL WHERE id=?''',
                     (status, error, json.dumps(receipts or []), now, approval['id']))
        conn.execute('UPDATE pr_channel_deliveries SET retry_at=0 WHERE approval_id=?', (approval['id'],))
        if next_review:
            enqueue_next(conn, approval, next_review, remaining, now)
            return
        all_receipts = run_receipts(conn, approval['execution_id'])
        merged = {(item['repository'], item['pull_number']) for item in all_receipts
                  if item['status'] == 'COMPLETED'}
        unresolved = [f"{item['repository']} #{item['pull_number']}"
                      for item in json.loads(approval['subjects_json']) + remaining
                      if (item['repository'], item['pull_number']) not in merged]
        output = json.dumps({'approval_status': status, 'merge_receipts': all_receipts, 'error': error,
                             'unresolved_pull_requests': unresolved if state == 'FAILED' else []})
        conn.execute('UPDATE workflow_step_runs SET status=?,output_data=?,error_message=?,completed_at=? WHERE id=?',
                     (state, output, error, now, approval['step_run_id']))
        conn.execute('UPDATE task_runs SET status=?,result=?,error=?,ended_at=? WHERE run_id=?',
                     (state.lower(), output, error, now, approval['task_id']))
        conn.execute('UPDATE workflow_executions SET status=?,error_message=?,completed_at=? WHERE id=?',
                     (state, error, now, approval['execution_id']))
        if all(receipt.get('status') in ('COMPLETED', 'NOT_DISPATCHED') for receipt in all_receipts):
            from storage.workflow_resource_locks import release_rejected_pause
            release_rejected_pause(conn, approval['execution_id'])


def resolve(db, approval, approve, approver_check):
    from integrations.pr_approval_policy import fresh_review
    from integrations.tool_scopes import execution_context, require_initiator
    receipts = []
    try:
        approver_check()
        if approval['expires_at'] <= datetime.now().isoformat():
            raise ToolAccessError('This approval expired. Create a fresh run.')
        execution = db.get_workflow_execution(approval['execution_id'])
        workflow = db.get_workflow(execution.workflow_id) if execution else None
        if (not execution or execution.status != 'WAITING_APPROVAL' or not workflow
                or workflow.organization_id != approval['organization_id'] or workflow.department_id != approval['department_id']
                or workflow.revision != approval['workflow_revision']):
            raise ToolAccessError('The waiting execution or workflow revision changed.')
        context = execution_context(db, execution.id) or {}
        require_initiator(db, context.get('initiator_id'), workflow.organization_id, workflow.department_id)
        if not approve:
            finish(db, approval, 'REJECTED', 'Rejected by the human approver.')
            return
        config = json.loads(approval['config_json'])
        subjects = json.loads(approval['subjects_json'])
        if config['merge_after_approval']:
            if len(subjects) != 1:
                raise ToolAccessError('Merging requires a separate approval per PR. Start a fresh run.')
            from integrations.pr_merge import merge_subject
            merge_subject(db, approval, subjects[0], approver_check, receipts)
            from .pr_approval_sequence import advance_confirmed
            advance_confirmed(db, approval['id'])
            return
        else:
            for subject in subjects:
                approver_check()
                fresh_review(db, approval, subject, False, approver_check)
        finish(db, approval, 'APPROVED', receipts=receipts)
    except Exception as exc:
        message = str(exc) if isinstance(exc, ToolAccessError) else 'Approval action failed; an external outcome may be unknown. No automatic retry.'
        merged = any(receipt['status'] == 'COMPLETED' for receipt in receipts)
        finish(db, approval, 'APPROVED' if merged else 'FAILED', message, receipts)


def expire_if_due(db, approval):
    if approval['status'] != 'PENDING' or approval['expires_at'] > datetime.now().isoformat():
        return
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        claimed = conn.execute("UPDATE workflow_approvals SET status='EXPIRING' WHERE id=? AND status='PENDING' AND expires_at<=?",
                               (approval['id'], datetime.now().isoformat())).rowcount
    if claimed:
        finish(db, dict(approval), 'EXPIRED', 'Approval expired without a decision. Start a new review.')

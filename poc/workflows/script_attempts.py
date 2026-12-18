"""Persisted proof of an isolated script's completed exit and exact retry input."""
import hashlib
import json
import re

from .script_config import checkout_input, script_configuration

_SHA256 = re.compile(r'[0-9a-f]{64}')
_COMMIT = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')


def source_digest(inputs):
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def image_digest(image):
    return hashlib.sha256(image.encode()).hexdigest()


def exit_event(attempt, exit_code, status, inputs, image):
    return {'type': 'script_exit', 'attempt': attempt, 'exit_code': exit_code, 'status': status,
            'source_sha256': source_digest(inputs), 'image_sha256': image_digest(image)}


def script_attempt_evidence(conn, step, execution_id, task_id, status):
    """Accept only a task exit recorded after confirmed workspace release."""
    row = conn.execute("""SELECT t.exit_code,t.events,t.retry_count,t.status AS task_status,w.workspace_json
        FROM workflow_step_runs s JOIN task_runs t ON t.run_id=s.task_run_id
        JOIN workflow_repo_workspaces w ON w.task_id=t.run_id AND w.execution_id=s.execution_id
        JOIN workflow_executions x ON x.id=s.execution_id JOIN workflows f ON f.id=x.workflow_id
        WHERE s.execution_id=? AND s.step_key=? AND s.task_run_id=? AND s.status=?
          AND t.agent_id=s.agent_id AND t.organization_id=f.organization_id AND x.department_id=f.department_id""",
        (execution_id, step.key, task_id, status)).fetchone()
    if not row or row['task_status'] != status.lower() or type(row['exit_code']) is not int:
        return None
    try:
        config = script_configuration(step)
        attempt = row['retry_count'] - step.retry_count + 1
        if not 1 <= attempt <= step.max_retries + 1:
            return None
        if (row['exit_code'] in config.success_exit_codes) != (status == 'COMPLETED'):
            return None
        events = json.loads(row['events'] or '[]')
        event, = [item for item in events if isinstance(item, dict) and item.get('type') == 'script_exit']
        workspace = json.loads(row['workspace_json'])
        if (type(event['attempt']) is not int or event['attempt'] != attempt or event['status'] != status
                or type(event['exit_code']) is not int or event['exit_code'] != row['exit_code']
                or not _SHA256.fullmatch(event['source_sha256']) or not _SHA256.fullmatch(event['image_sha256'])
                or workspace['task_id'] != task_id or workspace['execution_id'] != execution_id
                or workspace['step_key'] != step.key or workspace['mode'] != 'read'
                or workspace['execution_backend'] != 'script.run' or workspace['state'] != 'RELEASED'
                or event['image_sha256'] != image_digest(workspace['image'])):
            return None
        evidence = {'source_sha256': event['source_sha256'], 'image_sha256': event['image_sha256']}
        if checkout_input(step) is None:
            from integrations.repo_workspace import workspace_configuration
            target = workspace_configuration(step)
            commit = workspace['commit']
            if (workspace['repository'] != target.repository or workspace['connector_id'] != target.connector_id
                    or not _COMMIT.fullmatch(commit) or event['source_sha256'] != source_digest(
                        {'repository': target.repository, 'commit': commit})):
                return None
            evidence['commit'] = commit
        return evidence
    except (AttributeError, ValueError, KeyError, TypeError, RecursionError):
        return None

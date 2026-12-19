"""Read workflow PR impact using durable publication evidence and provider facts."""
from collections import defaultdict
import json
import re

from integrations.tool_definitions import resource_values, valid_repository
from integrations.github_revert_evidence import valid_target_branch

_SHA = re.compile(r'[0-9a-f]{40}')


def _epoch(column):
    # Legacy app ISO timestamps are local. SQLite CURRENT_TIMESTAMP is UTC.
    return f"""CASE WHEN substr({column},11,1)='T' AND instr(substr({column},12),'+')=0
        AND instr(substr({column},12),'-')=0 AND upper(substr({column},-1))<>'Z'
        THEN unixepoch({column},'utc') ELSE unixepoch({column}) END"""


_REPOSITORY_RECEIPTS = f"""
    SELECT w.id workflow_id,w.name,w.department_id workflow_department,e.id execution_id,
        e.department_id,c.connector_id,
        json_extract(c.arguments,'$.repository') repository,json_extract(c.arguments,'$.branch') branch,
        json_extract(c.result,'$.pull_request_number') pull_number,
        json_extract(c.result,'$.pull_request_url') url,
        json_extract(c.result,'$.commit') commit_sha,
        {_epoch('c.started_at')} earliest,{_epoch('c.completed_at')} acknowledged,
        c.id evidence_id,json_extract(c.arguments,'$.base') target_ref,c.agent_id
      FROM mcp_tool_calls c
      JOIN mcp_tools tool ON c.tool_id=tool.id AND c.connector_id=tool.connector_id
      JOIN workflow_step_runs step ON step.task_run_id=c.task_id AND step.agent_id=c.agent_id
      JOIN task_runs t ON t.run_id=c.task_id AND t.agent_id=c.agent_id
      JOIN workflow_executions e ON e.id=step.execution_id
      JOIN workflows w ON w.id=e.workflow_id AND w.organization_id=t.organization_id
      JOIN mcp_connectors m ON m.id=c.connector_id AND m.organization_id=w.organization_id
     WHERE w.organization_id=? AND e.trigger_type<>'PLAYGROUND' AND m.provider='github'
       AND c.status='COMPLETED' AND tool.name='open_pull_request' AND c.run_id=c.task_id
       AND c.id GLOB 'call_repo_*'
       AND (SELECT COUNT(*) FROM workflow_step_runs other WHERE other.task_run_id=c.task_id)=1
       AND CASE WHEN json_valid(c.arguments) AND json_valid(c.result) THEN
           json_extract(c.result,'$.changed')=1 AND json_extract(c.arguments,'$.commit')=json_extract(c.result,'$.commit')
           AND json_extract(c.arguments,'$.branch')=json_extract(c.result,'$.branch') END
"""

_SHARED_RECEIPTS = f"""
    SELECT w.id,w.name,w.department_id,e.id,e.department_id,p.connector_id,
        p.repository,p.branch,p.pull_request_number,p.pull_request_url,p.commit_oid,
        {_epoch('e.created_at')},{_epoch('p.updated_at')},p.execution_id,p.base_branch,p.publisher_agent_id
      FROM shared_workspace_publications p
      JOIN shared_run_workspaces ws ON ws.execution_id=p.execution_id AND ws.organization_id=p.organization_id
      JOIN workflow_executions e ON e.id=p.execution_id AND e.workflow_id=ws.workflow_id
      JOIN workflows w ON w.id=e.workflow_id AND w.organization_id=ws.organization_id
      JOIN mcp_connectors m ON m.id=p.connector_id AND m.organization_id=w.organization_id
     WHERE w.organization_id=? AND e.trigger_type<>'PLAYGROUND' AND m.provider='github'
       AND p.state='PR_CONFIRMED' AND p.connector_id=ws.connector_id AND p.repository=ws.repository
"""


def _receipt_sources(conn, organization_id):
    has_shared = conn.execute("""SELECT COUNT(*) FROM sqlite_master WHERE type='table'
        AND name IN ('shared_run_workspaces','shared_workspace_publications')""").fetchone()[0] == 2
    sources = [_REPOSITORY_RECEIPTS]
    organizations = [organization_id]
    if has_shared:
        sources.append(_SHARED_RECEIPTS)
        organizations.append(organization_id)
    return ' UNION ALL '.join(sources), organizations


def _receipts(conn, organization_id, start, end, *, execution_id=None):
    sources, organizations = _receipt_sources(conn, organization_id)
    query = """WITH candidates AS ({sources}) SELECT * FROM candidates
        WHERE acknowledged BETWEEN ? AND ? AND earliest<=acknowledged
          AND (? IS NULL OR execution_id=?)
        ORDER BY acknowledged DESC,evidence_id""".format(sources=sources)
    return conn.execute(query, (*organizations, start, end, execution_id, execution_id)).fetchall()


def due_publications(db, now):
    """Bounded current GitHub publication scan for durable scheduler claims."""
    with db._get_connection() as conn:
        organizations = conn.execute("""SELECT DISTINCT organization_id FROM mcp_connectors
            WHERE organization_id IS NOT NULL AND provider='github' AND status='CONNECTED'
            AND CASE WHEN json_valid(configuration) THEN
                json_type(configuration,'$.github_session_repositories')='object' END""").fetchall()
        due = []
        for org, in organizations:
            sources, parameters = _receipt_sources(conn, org)
            query = f"""WITH candidates AS ({sources})
                SELECT c.*,? organization_id,COALESCE(s.next_scan_at,0) due_at,
                    json_extract(ctx.context_json,'$.initiator_id') initiator_id
                FROM candidates c JOIN workflow_execution_tool_contexts ctx ON ctx.execution_id=c.execution_id
                JOIN mcp_connectors m ON m.id=c.connector_id AND m.status='CONNECTED'
                LEFT JOIN workflow_pr_impact_scans s ON s.organization_id=?
                    AND s.execution_id=c.execution_id AND s.evidence_id=c.evidence_id
                WHERE c.acknowledged BETWEEN ? AND ? AND c.earliest<=c.acknowledged
                    AND COALESCE(s.next_scan_at,0)<=? AND COALESCE(s.lease_until,0)<=?
                    AND CASE WHEN json_valid(m.configuration) THEN
                        json_type(m.configuration,'$.github_session_repositories')='object' END
                    AND CASE WHEN json_valid(ctx.context_json) THEN
                        json_type(ctx.context_json,'$.initiator_id')='text'
                        AND json_extract(ctx.context_json,'$.organization_id')=?
                        AND json_extract(ctx.context_json,'$.department_id')=c.department_id END
                ORDER BY due_at,c.acknowledged,c.evidence_id"""
            rows = conn.execute(query, (*parameters, org, org, now - 30 * 86400, now, now, now, org)).fetchall()
            due.extend(dict(row) for row in _attributions(rows)
                       if row['initiator_id'] and row['agent_id'] and valid_target_branch(row['target_ref']))
    return sorted(due, key=lambda row: (row['due_at'], row['acknowledged'], row['organization_id'], row['evidence_id']))


def publication_subject(db, organization_id, execution_id, evidence_id, now):
    with db._get_connection() as conn:
        rows = _receipts(conn, organization_id, 0, now, execution_id=execution_id)
    matches = [dict(row) for row in _attributions(rows) if row['evidence_id'] == evidence_id]
    if len(matches) == 1 and matches[0]['target_ref'] and matches[0]['agent_id']:
        return matches[0]
    return None


def _scope(connector, repository):
    try:
        configuration = json.loads(connector['configuration'])
        repositories = configuration['github_session_repositories']
        installation = configuration['github_installation_id']
        matches = [key for key, name in repositories.items() if repository == name]
        if (repository in resource_values(configuration, 'repositories')
                and type(installation) is int and 0 < installation < 2**63 and len(matches) == 1
                and matches[0].isascii() and matches[0].isdecimal() and matches[0] == str(int(matches[0]))):
            return str(installation), matches[0]
    except (TypeError, ValueError, AttributeError, KeyError):
        pass
    return None


def _attributions(rows):
    subjects = defaultdict(list)
    for row in rows:
        number, repository, branch = row['pull_number'], row['repository'], row['branch']
        if (not isinstance(repository, str) or not valid_repository(repository)
                or type(number) is not int or not 0 < number < 2**63
                or not isinstance(branch, str) or not branch.startswith('agent/')
                or not isinstance(row['commit_sha'], str) or not _SHA.fullmatch(row['commit_sha'])
                or row['url'] != f'https://github.com/{repository}/pull/{number}'):
            continue
        subjects[(row['connector_id'], repository, number)].append(row)
    # Ambiguous ownership is omitted before applying caller-specific visibility.
    return [values[0] for values in subjects.values() if len({item['execution_id'] for item in values}) == 1
            and len({(item['branch'], item['commit_sha']) for item in values}) == 1]


def _summarize(events, commit_sha):
    if not any(item['head_sha'] == commit_sha for item in events):
        return 'UNOBSERVED', None, None, None
    identities = {(item['pull_id'], item['opened_at']) for item in events}
    merged = {(item['occurred_at'], item['merge_sha']) for item in events if item['state'] == 'MERGED'}
    if len(identities) > 1 or len(merged) > 1:
        return 'UNOBSERVED', None, None, None
    comments = sum(item['state'] == 'REVIEW_COMMENT' for item in events)
    if merged:
        merged_at, sha = next(iter(merged))
        pull_id, opened_at = next(iter(identities))
        return 'MERGED', merged_at - opened_at, comments, (pull_id, sha)
    lifecycle = [item for item in events if item['state'] != 'REVIEW_COMMENT']
    if lifecycle:
        newest = max(item['occurred_at'] for item in lifecycle)
        latest = {item['state'] for item in lifecycle if item['occurred_at'] == newest}
        if len(latest) == 1:
            return latest.pop(), None, comments, None
    return 'UNOBSERVED', None, comments if events else None, None


def read_impact(db, organization_id, start, end, *, visible):
    with db._get_connection() as conn:
        conn.execute('BEGIN')
        rows = _receipts(conn, organization_id, start, end)
        connectors = {row['id']: row for row in conn.execute("""SELECT id,configuration FROM mcp_connectors
            WHERE organization_id=? AND provider='github' AND status='CONNECTED'""", (organization_id,))}
        groups = {}
        for row in _attributions(rows):
            connector = connectors.get(row['connector_id'])
            binding = _scope(connector, row['repository']) if connector else None
            if not binding or not visible(dict(row)):
                continue
            events = conn.execute("""SELECT pull_id,opened_at,state,occurred_at,merge_sha,head_sha FROM workflow_pr_impact_events
                WHERE organization_id=? AND connector_id=? AND installation_id=? AND repository_id=?
                AND repository=? AND pull_number=? AND head_ref=? AND opened_at BETWEEN ? AND ?
                AND occurred_at<=?""",
                (organization_id, row['connector_id'], *binding, row['repository'], row['pull_number'], row['branch'],
                 row['earliest'] - 30, row['acknowledged'] + 30, end)).fetchall()
            state, elapsed, comments, merged_identity = _summarize(events, row['commit_sha'])
            group = groups.setdefault(row['workflow_id'], dict(workflow_id=row['workflow_id'], name=row['name'],
                pull_requests=0, merged=0, open=0, closed=0, unobserved=0, review_comments_observed=0,
                pull_requests_with_observations=0, reverted=0, merge_times=[]))
            group['pull_requests'] += 1
            group[state.lower()] += 1
            if merged_identity and conn.execute("""SELECT 1 FROM workflow_pr_impact_reverts
                    WHERE organization_id=? AND connector_id=? AND installation_id=? AND repository_id=?
                      AND pull_id=? AND merge_sha=? AND target_ref=? AND observed_at<=? LIMIT 1""",
                    (organization_id, row['connector_id'], *binding, *merged_identity, row['target_ref'], end)).fetchone():
                group['reverted'] += 1
            if comments is not None:
                group['pull_requests_with_observations'] += 1
                group['review_comments_observed'] += comments
            if elapsed is not None:
                group['merge_times'].append(elapsed)
    for group in groups.values():
        durations = group.pop('merge_times')
        group['average_time_to_merge_seconds'] = round(sum(durations) / len(durations), 1) if durations else None
    return sorted(groups.values(), key=lambda group: (-group['pull_requests'], group['workflow_id']))

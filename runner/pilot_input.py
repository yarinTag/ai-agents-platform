"""Private input path for tool-free v5 submissions. No user-selected source inventory."""
import base64
import json

from storage.artifact_access import PostgresArtifactAccess
from storage.artifact_input_assembly import PostgresArtifactInputAssembler
from storage.artifact_postgres import PostgresArtifacts
from storage.runner_postgres import RunnerConflict
from storage.runner_submissions import current_input
from .input_payload import verify_input_payload
from .models import RunnerPlan


def _inventory(cursor, row):
    if not row.get('submission_task_id'):
        raise RunnerConflict('An installed pilot submission is required.')
    body = current_input(cursor, row)
    plan = RunnerPlan.model_validate_json(row['plan_json'])
    verify_input_payload(plan, row['installation_id'], body)
    parts = json.loads(body)['sources']
    return [dict(source=part['source'], content=base64.b64decode(part['content_base64'], validate=True))
            for part in parts]


def _can_read(cursor, row, source):
    return any(item['source'] == source for item in _inventory(cursor, row))


def _read_only(cursor, row, action):
    return action == 'read' and bool(row.get('submission_task_id'))


def _no_sharing(cursor, actor, org, action):
    return False


def bind_pilot_input(journal, blobs, org, attempt, token, epoch):
    """Use the same journal and private audience through preparation and read-back."""
    with journal.transaction(org) as cursor:
        row, installation = journal.locked_attempt(cursor, org, attempt)
        journal.check_owner(cursor, row, installation, token, epoch)
        sources = _inventory(cursor, row)
    access = PostgresArtifactAccess(journal, _can_read, _no_sharing)
    artifacts = PostgresArtifacts(journal, blobs, _read_only, access=access)
    access.bind_inputs(org, attempt, token, epoch, sources=[s['source'] for s in sources], parents=[])
    return PostgresArtifactInputAssembler(artifacts), sources

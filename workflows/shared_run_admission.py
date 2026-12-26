"""Serialize shared engine dispatch and recovery on the same private host."""
from functools import wraps
from contextvars import ContextVar
from hashlib import sha256
from inspect import signature
import json
from uuid import uuid4

import yaml

from integrations.repo_cache import _lock, _private_directory
from storage.shared_workflow_runs import admit_shared_run

_held_run = ContextVar('shared_workflow_run_lock', default=None)


def declares_shared_workspace(workflow):
    try:
        try:
            raw = json.loads(workflow.definition_json)
        except ValueError:
            raw = yaml.safe_load(workflow.definition_json)
    except (ValueError, yaml.YAMLError):
        return False
    return isinstance(raw, dict) and 'shared_workspace' in raw


def shared_run_lock(controller, execution_id, organization_id, *, timeout=30):
    folder = controller.root / 'run-locks'
    _private_directory(controller.root)
    _private_directory(folder)
    name = sha256(f'{organization_id}\0{execution_id}'.encode()).hexdigest()
    return _lock(folder / f'{name}.lock', timeout=timeout)


def lock_shared_execution(method):
    call_signature = signature(method)

    @wraps(method)
    def dispatch(engine, *args, **kwargs):
        controller = engine.shared_workspace_controller
        if controller is None:
            return method(engine, *args, **kwargs)
        call = call_signature.bind(engine, *args, **kwargs)
        workflow = engine.db.get_workflow(call.arguments['workflow_id'])
        if not workflow or not declares_shared_workspace(workflow):
            return method(engine, *args, **kwargs)
        approval_id = call.arguments.get('dag_approval_id')
        execution_id = call.arguments.get('execution_id')
        if approval_id:
            with engine.db._get_connection() as conn:
                approval = conn.execute("""
                    SELECT a.execution_id FROM workflow_dag_approvals a
                    JOIN workflow_executions x ON x.id=a.execution_id
                    WHERE a.id=? AND x.workflow_id=? AND a.organization_id=?
                """, (approval_id, workflow.id, workflow.organization_id)).fetchone()
            if approval is None:
                raise ValueError('Shared approval has no owning execution.')
            execution_id = approval['execution_id']
        if not execution_id:
            execution_id = f'wf_exec_{uuid4().hex[:12]}'
        call.arguments['execution_id'] = execution_id
        with shared_run_lock(controller, execution_id, workflow.organization_id):
            token = _held_run.set((controller, execution_id, workflow.organization_id))
            try:
                return method(*call.args, **call.kwargs)
            finally:
                _held_run.reset(token)

    return dispatch


def require_run_lock(controller, execution_id, organization_id):
    if _held_run.get() != (controller, execution_id, organization_id):
        raise ValueError('Shared execution changed before its host lock was acquired.')


def require_shared_admission(controller, workflow, execution_id, *, resume, playground, channel_claimed,
                             payload_hash):
    if not declares_shared_workspace(workflow) or controller is None or playground:
        return
    if not resume and not controller.admit_new:
        raise ValueError('Shared workspace admission is draining.')
    require_run_lock(controller, execution_id, workflow.organization_id)
    admit_shared_run(controller, workflow, execution_id, resume=resume, channel_claimed=channel_claimed,
                     payload_hash=payload_hash)

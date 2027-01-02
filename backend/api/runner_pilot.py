"""Opt-in PostgreSQL endpoints. No runtime or host queue dependency is loaded."""
from uuid import uuid4
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from backend.dependencies import get_db_manager
from storage.postgres_live_ports import BudgetExceededError
from storage.runner_postgres import RunnerConflict
from storage.runner_submissions import submit
from .tasks_models import TaskResponse
from .workflows_models import WorkflowExecutionResponse

router = APIRouter()


class NewTask(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    agent_id: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=32768)
    organization_id: str | None = None
    use_queue: bool = True


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    input: str = Field(default='', max_length=32768)


def _submit(request, db, kind, identifier, prompt):
    actor = request.state.access_actor
    from backend.security.firewall import get_prompt_firewall
    get_prompt_firewall().assert_clean_prompt(text=prompt, source='isolated_submission',
                                             db_manager=db, org_id=actor.organization_id, actor=actor.user_id)
    if request.query_params and (kind != 'workflow' or list(request.query_params.multi_items()) != [('use_queue','true')]):
        raise HTTPException(422, 'Unsupported isolated execution option.')
    key = request.headers.get('Idempotency-Key', uuid4().hex)
    if not key.isascii() or not key.isprintable() or not 1 <= len(key) <= 128 or key.strip() != key:
        raise HTTPException(422, 'Invalid Idempotency-Key.')
    try:
        return submit(db, actor, request.state.user.get('oidc_profile'), kind=kind,
                      request_id=key, identifier=identifier, prompt=prompt)
    except BudgetExceededError:
        raise HTTPException(409, 'Insufficient department budget.') from None
    except PermissionError:
        raise HTTPException(403, 'Pilot scope unavailable.') from None
    except (ValueError, RunnerConflict, RecursionError):
        raise HTTPException(409, 'Isolated execution cannot be admitted.') from None


@router.post('/tasks', status_code=201, response_model=TaskResponse)
@router.post('/tasks/', status_code=201, response_model=TaskResponse)
def create_task(task: NewTask, request: Request, db=Depends(get_db_manager)):
    if not task.use_queue or task.organization_id not in (None, request.state.access_actor.organization_id):
        raise HTTPException(422, 'Only current organization isolated queue admission is available.')
    return _submit(request, db, 'task', task.agent_id, task.prompt)


@router.post('/workflows/{workflow_id}/execute', status_code=202, response_model=WorkflowExecutionResponse)
def execute_workflow(workflow_id: str, request: Request, payload: Input | None = None, db=Depends(get_db_manager)):
    return _submit(request, db, 'workflow', workflow_id, payload.input if payload else '')


@router.post('/workflows/{workflow_id}/playground', status_code=202, response_model=WorkflowExecutionResponse)
def execute_playground(workflow_id: str, request: Request, payload: Input, db=Depends(get_db_manager)):
    return _submit(request, db, 'playground', workflow_id, payload.input)


def _operation(db, request, identifier, *, task, cancel=False):
    from storage.runner_queue import operation
    try:
        return operation(db, request.state.access_actor, identifier, task=task, cancel=cancel)
    except (PermissionError, RunnerConflict):
        raise HTTPException(404, 'Isolated run unavailable in this scope.') from None


@router.get('/tasks/{run_id}', response_model=TaskResponse)
def get_task(run_id: str, request: Request, db=Depends(get_db_manager)):
    return _operation(db, request, run_id, task=True)


@router.post('/tasks/{run_id}/cancel', response_model=TaskResponse)
def cancel_task(run_id: str, request: Request, db=Depends(get_db_manager)):
    return _operation(db, request, run_id, task=True, cancel=True)


@router.get('/workflows/executions/{execution_id}', response_model=WorkflowExecutionResponse)
def get_execution_status(execution_id: str, request: Request, db=Depends(get_db_manager)):
    return _operation(db, request, execution_id, task=False)


@router.post('/workflows/executions/{execution_id}/cancel', response_model=WorkflowExecutionResponse)
def cancel_workflow_execution(execution_id: str, request: Request, db=Depends(get_db_manager)):
    return _operation(db, request, execution_id, task=False, cancel=True)


class ReviewVote(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    approved: bool
    evidence_sha256: str = Field(pattern='^[a-f0-9]{64}$')


@router.get('/workflows/dag-approvals')
def list_dag_approvals(request: Request, department_id: str, view: Literal['pending','history']='pending',
                       kind: Literal['checkpoint','terminal']='checkpoint', after: str='', execution_id: str='',
                       db=Depends(get_db_manager)):
    from storage.runner_review_inbox import inbox
    if kind=='terminal':
        return dict(items=[],next_after=None)
    if len(after)>256 or len(execution_id)>200:
        raise HTTPException(422,'Invalid approval cursor.')
    try:
        return inbox(db,request.state.access_actor,request.state.user.get('oidc_profile'),
                     department_id,view,after,execution_id)
    except (ValueError,PermissionError):
        raise HTTPException(403,'Review scope unavailable.') from None


def _review(request, db, execution, step, vote=None):
    from storage.runner_reviews import review
    try:
        return review(db, request.state.access_actor, request.state.user.get('oidc_profile'), execution, step, vote)
    except (PermissionError, ValueError, RecursionError):
        raise HTTPException(404, 'Review unavailable in this scope or stale.') from None


@router.get('/workflows/executions/{execution_id}/approvals/{step_key}')
def get_review(execution_id: str, step_key: str, request: Request, db=Depends(get_db_manager)):
    return _review(request,db,execution_id,step_key)


@router.post('/workflows/executions/{execution_id}/approvals/{step_key}')
def decide_review(execution_id: str, step_key: str, request: Request, vote: ReviewVote, db=Depends(get_db_manager)):
    return _review(request,db,execution_id,step_key,vote)

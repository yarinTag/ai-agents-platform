"""Department registry, non-executing workflow previews, runs, gates and AI benchmarks."""
from typing import Annotated

from fastapi import APIRouter, Header, Request

from regression.definitions import Environment, Key, Preview, Suite
from .regression_common import Limit, Offset, Revision, registry
from .regression_gates_api import gates_router
from .regression_runs_api import runs_router

router = APIRouter()


@router.post('/suites', status_code=201)
def create_suite(request: Request, department_id: Key, body: Suite):
    with registry(request, department_id, 3) as repo:
        return repo.save(body)


@router.post('/environments', status_code=201)
def create_environment(request: Request, department_id: Key, body: Environment):
    with registry(request, department_id, 3) as repo:
        return repo.save(body)


@router.post('/suites/{suite_id}/revisions', status_code=201)
def revise_suite(request: Request, department_id: Key, suite_id: Key, expected_revision: Revision, body: Suite):
    with registry(request, department_id, 3) as repo:
        return repo.save(body, suite_id, expected_revision)


@router.post('/environments/{environment_id}/revisions', status_code=201)
def revise_environment(request: Request, department_id: Key, environment_id: Key,
                       expected_revision: Revision, body: Environment):
    with registry(request, department_id, 3) as repo:
        return repo.save(body, environment_id, expected_revision)


@router.get('/suites')
def list_suites(request: Request, department_id: Key, limit: Limit = 10, offset: Offset = 0):
    with registry(request, department_id, 1) as repo:
        return repo.page('suite', None, limit, offset)


@router.get('/environments')
def list_environments(request: Request, department_id: Key, limit: Limit = 10, offset: Offset = 0):
    with registry(request, department_id, 1) as repo:
        return repo.page('environment', None, limit, offset)


@router.get('/suites/{suite_id}/revisions')
def suite_history(request: Request, department_id: Key, suite_id: Key, limit: Limit = 10, offset: Offset = 0):
    with registry(request, department_id, 1) as repo:
        return repo.page('suite', suite_id, limit, offset)


@router.get('/environments/{environment_id}/revisions')
def environment_history(request: Request, department_id: Key, environment_id: Key,
                        limit: Limit = 10, offset: Offset = 0):
    with registry(request, department_id, 1) as repo:
        return repo.page('environment', environment_id, limit, offset)


@router.post('/suites/{suite_id}/preview')
def preview_suite(request: Request, department_id: Key, suite_id: Key, body: Preview):
    with registry(request, department_id, 2) as repo:
        return repo.preview(suite_id, body)


@router.post('/suites/{suite_id}/plans')
def freeze_plan(request: Request, department_id: Key, suite_id: Key, body: Preview,
                idempotency_key: Annotated[Key, Header()]):
    with registry(request, department_id, 2, freeze=True) as repo:
        return repo.freeze(suite_id, body, idempotency_key)


@router.get('/plans/{plan_id}')
def get_plan(request: Request, department_id: Key, plan_id: Key):
    with registry(request, department_id, 2) as repo:
        return repo.plan(plan_id)


router.include_router(runs_router)
router.include_router(gates_router)

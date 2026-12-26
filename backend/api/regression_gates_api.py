"""Baselines, comparisons, quality gates, waivers, datasets, impact mappings and triage API."""
from fastapi import APIRouter, Request

from regression.definitions import (
    BaselineContract,
    DatasetContract,
    ImpactMappingContract,
    Key,
    TriageRequest,
    WaiverContract,
)
from storage.regression_baselines_repo import BaselinesRepository
from storage.regression_triage_repo import TriageAndTriggerRepository
from .regression_common import Limit, Offset, Revision, registry

gates_router = APIRouter()


@gates_router.post('/suites/{suite_id}/baselines', status_code=201)
def create_baseline(request: Request, department_id: Key, suite_id: Key, body: BaselineContract):
    with registry(request, department_id, 3, write=True) as repo:
        return BaselinesRepository(repo).create_baseline(suite_id, body)


@gates_router.get('/suites/{suite_id}/baselines')
def list_baselines(request: Request, department_id: Key, suite_id: Key, limit: Limit = 20, offset: Offset = 0):
    with registry(request, department_id, 1) as repo:
        return BaselinesRepository(repo).list_baselines(suite_id, limit, offset)


@gates_router.get('/runs/{run_id}/comparisons')
def list_comparisons(request: Request, department_id: Key, run_id: Key):
    with registry(request, department_id, 1) as repo:
        return BaselinesRepository(repo).list_comparisons(run_id)


@gates_router.get('/runs/{run_id}/quality-gate')
def get_quality_gate(request: Request, department_id: Key, run_id: Key):
    with registry(request, department_id, 1) as repo:
        return BaselinesRepository(repo).get_gate_decision(run_id)


@gates_router.post('/runs/{run_id}/waivers', status_code=201)
def create_waiver(request: Request, department_id: Key, run_id: Key, body: WaiverContract):
    with registry(request, department_id, 3, write=True) as repo:
        return BaselinesRepository(repo).create_waiver(run_id, body)


@gates_router.get('/runs/{run_id}/waivers')
def list_waivers(request: Request, department_id: Key, run_id: Key):
    with registry(request, department_id, 1) as repo:
        return BaselinesRepository(repo).list_waivers(run_id)


@gates_router.post('/runs/{run_id}/triage', status_code=201)
def create_triage(request: Request, department_id: Key, run_id: Key, body: TriageRequest):
    with registry(request, department_id, 2, write=True) as repo:
        return TriageAndTriggerRepository(repo).create_triage(run_id, body)


@gates_router.get('/runs/{run_id}/triage')
def list_triage(request: Request, department_id: Key, run_id: Key):
    with registry(request, department_id, 1) as repo:
        return TriageAndTriggerRepository(repo).list_triage(run_id)


@gates_router.post('/datasets', status_code=201)
def create_dataset(request: Request, department_id: Key, body: DatasetContract):
    with registry(request, department_id, 3, write=True) as repo:
        return repo.save(body)


@gates_router.post('/datasets/{dataset_id}/revisions', status_code=201)
def revise_dataset(request: Request, department_id: Key, dataset_id: Key, expected_revision: Revision, body: DatasetContract):
    with registry(request, department_id, 3, write=True) as repo:
        return repo.save(body, dataset_id, expected_revision)


@gates_router.get('/datasets')
def list_datasets(request: Request, department_id: Key, limit: Limit = 20, offset: Offset = 0):
    with registry(request, department_id, 1) as repo:
        return repo.page('dataset', None, limit, offset)


@gates_router.get('/datasets/{dataset_id}/revisions')
def dataset_history(request: Request, department_id: Key, dataset_id: Key, limit: Limit = 20, offset: Offset = 0):
    with registry(request, department_id, 1) as repo:
        return repo.page('dataset', dataset_id, limit, offset)


@gates_router.post('/impact-mappings', status_code=201)
def create_impact_mapping(request: Request, department_id: Key, body: ImpactMappingContract):
    with registry(request, department_id, 3, write=True) as repo:
        return repo.save(body)


@gates_router.get('/impact-mappings')
def list_impact_mappings(request: Request, department_id: Key, limit: Limit = 20, offset: Offset = 0):
    with registry(request, department_id, 1) as repo:
        return repo.page('impact_mapping', None, limit, offset)

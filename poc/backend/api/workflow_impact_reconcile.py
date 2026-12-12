"""Read-only GitHub reconciliation of an authorized workflow publication."""
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from integrations.identity_proofs import InvalidProof
from integrations.tool_definitions import ToolAccessError
from workflows.impact_reconciliation import (ImpactScopeChanged, ImpactScopeDenied,
    reconcile_publication, reconciliation_scope)
from ..dependencies import get_db_manager
from ..security.identity import load_actor
from ..security.resource_access import Resources

router = APIRouter()


class ImpactReconciliation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    evidence_id: str = Field(min_length=1, max_length=150)
    revert_candidate_sha: str | None = Field(default=None, pattern=r'^[0-9a-f]{40}$')
    discover_revert: bool = False

    @model_validator(mode='after')
    def validate_revert_mode(self):
        if self.discover_revert and self.revert_candidate_sha is not None:
            raise ValueError('Choose a specific candidate or search the target branch.')
        return self


@router.post('/executions/{execution_id}/impact/reconcile')
def reconcile_workflow_impact(execution_id: str, body: ImpactReconciliation, request: Request,
                              response: Response, db=Depends(get_db_manager)):
    check_revert = bool(body.revert_candidate_sha or body.discover_revert)

    def scoped():
        actor = load_actor(request, db)
        expires = (getattr(request.state, 'user', None) or {}).get('exp')
        if not actor.user_id or not isinstance(expires, (int, float)) or time.time() >= expires:
            raise HTTPException(401, 'A current user session is required.')
        resources = Resources(actor)
        resources.require('execution', execution_id, level=2)
        result = reconciliation_scope(db, actor.organization_id, execution_id, body.evidence_id, actor.user_id,
                                      check_revert=check_revert)
        resources.require('connector', result[0]['connector_id'])
        return result

    try:
        result = reconcile_publication(db, scoped, discover=body.discover_revert, candidate=body.revert_candidate_sha)
    except (ImpactScopeChanged, InvalidProof):
        raise HTTPException(409, 'Publication or connector authority changed.') from None
    except ImpactScopeDenied:
        raise HTTPException(404, 'Publication evidence is unavailable within current policy.') from None
    except ToolAccessError:
        raise HTTPException(502, 'GitHub impact evidence could not be verified.') from None
    response.headers['Cache-Control'] = 'private, no-store'
    return result

"""Department-scoped GitHub branch discovery for workflow authoring."""
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..dependencies import get_db_manager
from ..security.identity import load_actor
from ..security.resource_access import Resources
from governance.policy import decide
from integrations.github_prs import GitHubReads
from integrations.repo_workspace import validate_repository_target
from integrations.tool_definitions import ToolAccessError, valid_repository

router = APIRouter()


@router.get('/connectors/{connector_id}/repos/{owner}/{repo}/branches')
def list_repository_branches(connector_id: str, owner: str, repo: str, request: Request,
                             response: Response, db=Depends(get_db_manager)):
    repository = f'{owner}/{repo}'
    if not valid_repository(repository):
        raise HTTPException(422, 'An exact GitHub repository is required.')

    def check(branch):
        expires = (getattr(request.state, 'user', None) or {}).get('exp')
        actor = load_actor(request, db)
        if not actor.user_id or not isinstance(expires, (int, float)) or time.time() >= expires:
            raise HTTPException(401, 'A current user session is required.')
        connector = Resources(actor).require('connector', connector_id)
        allowed = decide(db, actor.organization_id, actor.default_department(), connector_id,
                         'github.clone_repository', repository, user_id=actor.user_id,
                         purpose='authoring', branch=branch)['decision'] == 'allowed'
        return connector, allowed

    def authorize():
        # Discovery has no branch target. Each returned name gets its own decision.
        connector, allowed = check('')
        if not allowed:
            raise HTTPException(404, 'Repository not found in the authorized scope.')
        return connector

    try:
        client = GitHubReads(repository, authorize, {'contents': 'read'})
        rows, partial = client.pages('branches', maximum=2)
        partial |= len(rows) > 200
        names = set()
        for row in rows[:200]:
            name = row.get('name')
            if not isinstance(name, str) or not name or len(name) > 200:
                partial = True
                continue
            try:
                validate_repository_target(repository, name)
            except ValueError:
                partial = True
                continue
            names.add(name)
        branches = []
        for name in sorted(names):
            if check(name)[1]:
                branches.append(name)
        client.authorize()
    except ToolAccessError:
        raise HTTPException(502, 'Unable to read branches from GitHub.') from None
    response.headers['Cache-Control'] = 'no-store'
    return {'branches': branches, 'partial': partial}

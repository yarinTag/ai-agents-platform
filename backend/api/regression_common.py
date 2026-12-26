"""Shared FastAPI helpers and RBAC session context for regression API routers."""
from contextlib import contextmanager
from typing import Annotated

from fastapi import HTTPException, Query
from storage import regression_registry as store

Limit = Annotated[int, Query(ge=1, le=50)]
Offset = Annotated[int, Query(ge=0, le=1000000)]
Revision = Annotated[int, Query(ge=1, le=2147483647)]


@contextmanager
def registry(request, department, level, *, freeze=False, write=False):
    try:
        needs_write = write or level == 3 or freeze
        with store.session(request.state.access_actor, department, level, write=needs_write) as repo:
            yield repo
    except store.Unavailable as exc:
        raise HTTPException(503, 'Regression schema unavailable on this backend') from exc
    except PermissionError as exc:
        raise HTTPException(403, 'Personal department access required') from exc
    except store.Conflict as exc:
        raise HTTPException(409, 'Revision, workflow or target mismatch') from exc
    except LookupError as exc:
        raise HTTPException(404, 'Revision not found') from exc

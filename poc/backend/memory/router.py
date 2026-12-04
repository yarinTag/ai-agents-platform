"""
Project Shared Memory & Knowledge Base API endpoints.
Enables agents to persist and share architectural decisions, conventions, and learnings.
"""

from fastapi import APIRouter, HTTPException, Depends, Request, status
from typing import List, Optional, Dict, Any, Literal
from pydantic import BaseModel, ConfigDict, Field
from datetime import datetime

from ..dependencies import get_db_manager, get_event_bus
from persistence import DatabaseManager
from events import EventBus, PlatformEvent
from .access import has_declared_source, request_resources, require_memory, visible_memory
from ..security.identity import load_actor
from ..security.resource_access import Resources
from storage.memory import MemoryReviewConflict

router = APIRouter()


class MemoryCreate(BaseModel):
    category: str = Field(default="INSIGHT", pattern="^(ADR|CONVENTION|INSIGHT|LESSON|ARCHITECTURE|DECISION|LESSON_LEARNED|GENERAL)$")
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1)
    tags: Optional[List[str]] = None
    author_agent_id: Optional[str] = None
    source_task_id: Optional[str] = None
    source_run_id: Optional[str] = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class MemoryReview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=1, strict=True)


class MemoryQuarantine(MemoryReview):
    reason: Literal['SUSPICIOUS_CONTENT', 'INVALID_PROVENANCE', 'POLICY_REVIEW']


class MemoryReviewResult(BaseModel):
    id: str
    project_id: str
    quarantined: bool
    revision: int


@router.get("/{project_id}/memories")
async def list_memories(
    project_id: str,
    request: Request,
    category: Optional[str] = None,
    include_quarantined: bool = False,
    db: DatabaseManager = Depends(get_db_manager)
):
    """Retrieve shared knowledge memories for a project."""
    resources = request_resources(request)
    if include_quarantined:
        resources.actor.require(level=4)
    memories = db.list_project_memories(project_id=project_id, category=category,
                                       include_sourced=True, include_quarantined=include_quarantined)
    return [{**memory, 'quarantined': bool(memory['quarantined'])} for memory in memories if visible_memory(resources, project_id, memory,
                                                            include_quarantined=include_quarantined)]


@router.post("/{project_id}/memories", status_code=status.HTTP_201_CREATED)
async def create_memory(
    project_id: str,
    payload: MemoryCreate,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
    event_bus: EventBus = Depends(get_event_bus)
):
    """Save a new knowledge memory, ADR, or convention to the project pool."""
    resources = request_resources(request)
    memory = {
        "project_id": project_id,
        "category": payload.category,
        "title": payload.title,
        "content": payload.content,
        "tags": payload.tags or [],
        "author_agent_id": payload.author_agent_id,
        "source_task_id": payload.source_task_id,
        "source_run_id": payload.source_run_id,
        "confidence": payload.confidence
    }
    require_memory(resources, project_id, memory)
    if payload.author_agent_id is not None:
        resources.require('agent', payload.author_agent_id)
    mem = db.create_project_memory(memory)


    # Broadcast memory created event
    event_bus.publish(PlatformEvent(
        event_id=f"evt_{datetime.now().timestamp()}",
        event_type="memory.created",
        project_id=project_id,
        agent_id=payload.author_agent_id,
        payload={
            "id": mem["id"],
            **({} if has_declared_source(mem) else {"title": mem["title"]}),
            "category": mem["category"]
        },
        source="memory_api"
    ))

    return mem


@router.delete("/{project_id}/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(
    project_id: str,
    memory_id: str,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager)
):
    """Delete a memory item."""
    require_memory(request_resources(request), project_id, db.get_project_memory(memory_id), include_quarantined=True)
    success = db.delete_project_memory(memory_id)
    if not success:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory item not found")
    return None


def _review_memory(request, db, project_id, memory_id, payload, quarantined, reason):
    actor = request_resources(request).actor
    if not actor.user_id:
        raise HTTPException(403, 'A personal organization administrator is required.')

    def authorize(memory):
        current = load_actor(request, db)
        current.require(level=4)
        resources = Resources(current)
        resources.require('project', project_id)
        if not quarantined:
            require_memory(resources, project_id, memory, include_quarantined=True)

    try:
        return db.set_project_memory_quarantine(project_id, memory_id,
            expected_revision=payload.expected_revision, quarantined=quarantined, reason=reason,
            actor_id=actor.user_id, organization_id=actor.organization_id, authorize=authorize)
    except MemoryReviewConflict as error:
        raise HTTPException(409, str(error)) from None
    except LookupError:
        raise HTTPException(404, 'Memory not found in the authorized project.') from None
    except PermissionError:
        raise HTTPException(403, 'A current personal organization administrator is required.') from None


@router.post('/{project_id}/memories/{memory_id}/quarantine', response_model=MemoryReviewResult)
async def quarantine_memory(project_id: str, memory_id: str, payload: MemoryQuarantine,
                            request: Request, db: DatabaseManager = Depends(get_db_manager)):
    return _review_memory(request, db, project_id, memory_id, payload, True, payload.reason)


@router.post('/{project_id}/memories/{memory_id}/restore', response_model=MemoryReviewResult)
async def restore_memory(project_id: str, memory_id: str, payload: MemoryReview,
                         request: Request, db: DatabaseManager = Depends(get_db_manager)):
    return _review_memory(request, db, project_id, memory_id, payload, False, 'REVIEW_COMPLETED')


@router.get("/{project_id}/context-prompt")
async def get_context_prompt(
    project_id: str,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager)
):
    """Generate Markdown prompt containing all shared knowledge and ADRs for LLM prompt injection."""
    resources = request_resources(request)
    memories = [memory for memory in db.list_project_memories(project_id=project_id, include_sourced=True)
                if visible_memory(resources, project_id, memory)]
    if not memories:
        return {"context_prompt": "", "memories_count": 0}

    lines = ["# 🧠 PROJECT SHARED KNOWLEDGE & ACTIVE CONVENTIONS", ""]
    for m in memories:
        lines.append(f"### [{m['category']}] {m['title']}")
        lines.append(m['content'])
        if m.get('tags'):
            lines.append(f"*Tags: {', '.join(m['tags'])}*")
        lines.append("")

    return {
        "context_prompt": "\n".join(lines),
        "memories_count": len(memories)
    }

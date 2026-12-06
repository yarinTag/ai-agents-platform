"""Server-owned chat task admission; runtime acceptance is never fabricated."""
import inspect
from datetime import datetime

from fastapi import HTTPException
from runtime.models import AgentRun, TaskStatus
from ..security.identity import load_actor
from ..security.task_context import bind_task_context, require_task_principal


def select_conversation(db, agent_id, project_id, conversation_id):
    if conversation_id:
        conversation = db.get_conversation(conversation_id)
        if not conversation or conversation['agent_id'] != agent_id:
            raise HTTPException(404, 'Conversation not found for this agent.')
        return conversation
    sessions = db.list_agent_sessions(agent_id)
    if sessions:
        return next((item for item in sessions if item['status'] == 'ACTIVE'), sessions[0])
    return db.create_agent_session(agent_id, project_id=project_id, close_existing=False)


def conversation_project(db, conversation, requested):
    project = conversation.get('project_id')
    task = db.get_task_run(conversation.get('task_id')) if conversation.get('task_id') else None
    if project is None and task:
        project = task.project_id
    if requested is not None and project not in (None, requested):
        raise HTTPException(409, 'The project differs; start a new chat session.')
    return requested if requested is not None else project


def require_chat_task(db, request, task_id, agent_id, project_id, *, level=2):
    return require_task_principal(db, request, task_id, agent_id=agent_id,
                                  project_id=project_id, level=level)


async def start_chat_task(db, request, runtime, agent_id, project_id, prompt, task_id, session_id, conversation_id):
    previous = db.get_task_run(task_id)
    if previous:
        require_chat_task(db, request, task_id, agent_id, project_id)
        if session_id and session_id != previous.session_id:
            raise HTTPException(409, 'The model session differs from its owning task.')
        session_id = previous.session_id
    else:
        if session_id or db.get_chat_history(agent_id, limit=1, conversation_id=conversation_id):
            raise HTTPException(409, 'Unbound model state cannot be reused; start a new chat session.')
        actor = load_actor(request, db)
        run = AgentRun(run_id=task_id, agent_id=agent_id, project_id=project_id,
            prompt=prompt, status=TaskStatus.QUEUED, created_at=datetime.now(),
            organization_id=actor.organization_id)
        db.save_task_run(run)
        try:
            bind_task_context(db, request, run)
        except Exception:
            run.status, run.error, run.ended_at = TaskStatus.FAILED, 'Chat admission denied', datetime.now()
            db.save_task_run(run)
            raise
    try:
        result = runtime.start_task(prompt=prompt, agent_id=agent_id,
            project_id=project_id, session_id=session_id, task_id=task_id)
        if inspect.isawaitable(result):
            result = await result
        if getattr(result, 'run_id', str(result)) != task_id:
            raise RuntimeError('Runtime changed the prepared chat task identity.')
    except Exception as error:
        if not previous:
            run.status, run.error, run.ended_at = TaskStatus.FAILED, 'Chat dispatch unavailable', datetime.now()
            db.save_task_run(run)
        raise HTTPException(503, 'Chat dispatch unavailable') from error
    return task_id


async def resume_chat_task(db, request, runtime, task_id, project_id, answer, interactions):
    task = db.get_task_run(task_id)
    level = 3 if (task and task.status == TaskStatus.PENDING_APPROVAL) else 2
    require_task_principal(db, request, task_id, project_id=project_id, level=level)
    from ..security.resource_access import Resources
    resources = Resources(load_actor(request, db))
    for interaction in interactions:
        resources.require('interaction', interaction['id'],
            2 if interaction.get('interaction_type') == 'QUESTION' else 3)
    try:
        result = runtime.resume_task(task_id, answer)
        if inspect.isawaitable(result):
            result = await result
        if getattr(result, 'run_id', str(result)) != task_id:
            raise RuntimeError('Runtime changed the resumed chat task identity.')
    except Exception as error:
        raise HTTPException(503, 'Chat resume unavailable') from error

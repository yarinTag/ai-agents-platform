"""Project conversation metadata through current project and task authority."""
def conversation_visible(db, resources, conversation):
    if not resources.allows("agent", conversation.get("agent_id")):
        return False
    if conversation.get("project_id") and not resources.allows("project", conversation["project_id"]):
        return False
    task_id = conversation.get("task_id")
    task = resources.get("task", task_id)
    if task:
        return (resources.allows("task", task_id) and task.agent_id == conversation["agent_id"]
                and conversation.get("project_id") in (None, task.project_id))
    # A newly created session has a server-generated placeholder, but legacy
    # orphaned transcripts must never be treated as a fresh, unbound session.
    return (not task_id or task_id == "task_" + conversation["id"].removeprefix("conv_")) and not db.get_chat_history(
        conversation["agent_id"], conversation_id=conversation["id"], limit=1)


def project_conversation(db, resources, conversation):
    result = dict(conversation)
    parent = result.get("supervisor_agent_id")
    parent_session = result.get("supervisor_session_id")
    supervisor = db.get_conversation(parent_session) if parent_session else None
    if not parent or not resources.allows("agent", parent):
        result.update(supervisor_agent_id=None, supervisor_agent_name=None)
    if not supervisor or supervisor["agent_id"] != parent or not conversation_visible(db, resources, supervisor):
        result.update(supervisor_session_id=None, supervisor_session_title=None)
    return result


def visible_sessions(db, resources, agent):
    return [project_conversation(db, resources, row) for row in db.list_agent_sessions(agent)
            if conversation_visible(db, resources, row)]

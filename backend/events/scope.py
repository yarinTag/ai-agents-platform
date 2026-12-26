"""Tenant filter for streamed platform events.

Events carry no organization, so ownership is resolved from the event's task,
agent or project. Events that cannot be attributed to the caller's organization
are never streamed (fail closed).
"""
from typing import Any, Dict, Optional
import time

from ..memory.access import visible_memory
from ..security.identity import Actor, LEVELS
from ..security.resource_access import Resources

_TASK_ACTIVITY_TYPES = {'execution.started', 'execution.thought', 'execution.tool.start',
                        'execution.tool.end', 'execution.output', 'agent.thinking'}


class EventScope:
    def __init__(self, db_manager, scope: Dict[str, Any]):
        self.db = db_manager
        self.org_id: Optional[str] = scope.get("org_id")
        self.is_org_admin = bool(scope.get("is_org_admin"))
        self.department_ids = set(scope.get("department_ids") or [])
        self.user_id = scope.get("user_id")
        self.selected_department = scope.get("selected_department_id")
        self.expires_at = scope.get("expires_at")

    def active(self) -> bool:
        return self._current_resources() is not None

    def _current_resources(self):
        if not self.org_id or (self.expires_at and time.time() > self.expires_at):
            return None
        if self.user_id:
            user = self.db.get_user(self.user_id)
            if (not user or user.status != "ACTIVE" or user.organization_id != self.org_id
                    or user.role not in LEVELS):
                return None
            self.is_org_admin = user.role == "ORG_ADMIN"
            self.department_ids = {m["department_id"] for m in self.db.get_user_departments(self.user_id)
                                   if m.get("organization_id") == self.org_id and m.get("department_role") in ("MEMBER", "OPERATOR", "MANAGER", "ORG_ADMIN")}
        return self._resources()

    def allows(self, event) -> bool:
        # Refresh identity and department authority for every event. Within
        # that event, reuse the same resource projection and task lookup.
        resources = self._current_resources()
        if resources is None:
            return False
        if event.event_type in _TASK_ACTIVITY_TYPES:
            if not resources.allows('task', event.task_id):
                return False
            task = resources.get('task', event.task_id)
            return task.agent_id == event.agent_id and task.project_id == event.project_id
        if event.task_id:
            if not resources.allows('task', event.task_id):
                return False
            if event.agent_id and not resources.allows('agent', event.agent_id):
                return False
            if event.project_id and not resources.allows('project', event.project_id):
                return False
        if event.event_type == 'memory.created':
            identifier = event.payload.get('id') if isinstance(event.payload, dict) else None
            if not isinstance(identifier, str) or not identifier:
                return False
            memory = self.db.get_project_memory(identifier)
            if not memory:
                return False
            if not visible_memory(resources, event.project_id, memory):
                return False
        key = (event.task_id, event.agent_id, event.project_id)
        # Ownership/membership can move or be revoked while a stream remains open.
        owner = self.db.get_event_owner(*key)
        if not owner or owner["organization_id"] != self.org_id:
            return False
        department = owner.get("department_id")
        # Org-wide subjects (no department) are visible to every member of the organization.
        if department and self.selected_department and department != self.selected_department:
            return False
        return self.is_org_admin or (bool(self.department_ids) and (department is None or department in self.department_ids))

    def _resources(self):
        departments = ({item.id: 4 for item in self.db.list_departments(organization_id=self.org_id) if item}
                       if self.is_org_admin else {identifier: 1 for identifier in self.department_ids})
        if self.selected_department and self.selected_department not in departments:
            return None
        return Resources(Actor(self.db, self.org_id, self.user_id,
                               'ORG_ADMIN' if self.is_org_admin else 'MEMBER', departments,
                               selected_department=self.selected_department))

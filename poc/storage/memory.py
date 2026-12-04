"""Memory persistence operations; dependencies are injected callbacks."""
from .row_mapping import decode_json_columns
from .audit import AuditRepository
from datetime import datetime
from typing import Any, Dict, List, Optional
import json
import uuid


class MemoryReviewConflict(ValueError):
    pass


class MemoryRepository:
    def __init__(self, connection_factory):
        self._get_connection = connection_factory

    def create_project_memory(self, memory_data: Dict[str, Any]) -> Dict[str, Any]:
        """Save a new knowledge insight, ADR, or convention to the project memory."""
        mem_id = memory_data.get('id') or f"mem_{uuid.uuid4().hex[:12]}"
        now = datetime.now().isoformat()
        tags = memory_data.get('tags')
        tags_str = json.dumps(tags) if isinstance(tags, (list, dict)) else tags

        source_task_id = memory_data.get('source_task_id')
        source_run_id = memory_data.get('source_run_id')
        confidence = memory_data.get('confidence', 1.0)

        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO project_memories (
                    id, project_id, category, title, content, tags, author_agent_id,
                    source_task_id, source_run_id, confidence, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                mem_id,
                memory_data['project_id'],
                memory_data.get('category', 'INSIGHT'),
                memory_data['title'],
                memory_data['content'],
                tags_str,
                memory_data.get('author_agent_id'),
                source_task_id,
                source_run_id,
                confidence,
                now,
                now
            ))
            conn.commit()


        return self.get_project_memory(mem_id)

    def get_project_memory(self, memory_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a specific memory item by ID."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM project_memories WHERE id = ?", (memory_id,)).fetchone()
            if not row:
                return None
            return decode_json_columns(row, 'tags')

    def list_project_memories(
        self,
        project_id: str,
        category: Optional[str] = None,
        *,
        include_sourced: bool = False,
        include_quarantined: bool = False
    ) -> List[Dict[str, Any]]:
        """Task-sourced content requires an explicit initiator-aware reader."""
        query = "SELECT * FROM project_memories WHERE project_id = ?"
        params: List[Any] = [project_id]
        if include_quarantined is not True:
            query += " AND quarantined = 0"
        if include_sourced is not True:
            query += " AND source_task_id IS NULL AND source_run_id IS NULL"
        if category:
            query += " AND category = ?"
            params.append(category)
        query += " ORDER BY updated_at DESC"

        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [decode_json_columns(row, 'tags') for row in rows]

    def delete_project_memory(self, memory_id: str) -> bool:
        """Delete a shared memory item."""
        with self._get_connection() as conn:
            cur = conn.execute("DELETE FROM project_memories WHERE id = ?", (memory_id,))
            conn.commit()
            return cur.rowcount > 0

    def set_project_memory_quarantine(self, project_id, memory_id, *, expected_revision,
                                      quarantined, reason, actor_id, organization_id, authorize):
        """Personal-admin CAS and content-free audit share one SQLite transaction."""
        reasons = {'SUSPICIOUS_CONTENT', 'INVALID_PROVENANCE', 'POLICY_REVIEW'} if quarantined else {'REVIEW_COMPLETED'}
        if (type(expected_revision) is not int or expected_revision < 1 or type(quarantined) is not bool
                or reason not in reasons or not callable(authorize)):
            raise ValueError('Invalid memory review transition.')
        with self._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            user = conn.execute('SELECT organization_id,role,status FROM users WHERE id=?', (actor_id,)).fetchone()
            if (not user or user['organization_id'] != organization_id
                    or user['role'] != 'ORG_ADMIN' or user['status'] != 'ACTIVE'):
                raise PermissionError('A current personal organization administrator is required.')
            row = conn.execute('SELECT m.* FROM project_memories m JOIN projects p ON p.id=m.project_id '
                'WHERE m.id=? AND m.project_id=? AND p.organization_id=?',
                (memory_id, project_id, organization_id)).fetchone()
            if row is None:
                raise LookupError('Memory not found in the authorized project.')
            authorize(decode_json_columns(row, 'tags'))
            if row['revision'] != expected_revision:
                raise MemoryReviewConflict('Memory revision changed. Reload before reviewing.')
            result = {'id': memory_id, 'project_id': project_id,
                      'quarantined': quarantined, 'revision': row['revision']}
            if bool(row['quarantined']) == quarantined:
                return result
            now = datetime.now().isoformat()
            updated = conn.execute('UPDATE project_memories SET quarantined=?,revision=revision+1,updated_at=? '
                         'WHERE id=? AND project_id=? AND revision=?',
                         (int(quarantined), now, memory_id, project_id, expected_revision))
            if updated.rowcount != 1:
                raise MemoryReviewConflict('Memory revision changed. Reload before reviewing.')
            result['revision'] += 1
            AuditRepository(self._get_connection).log_audit(
                action='MEMORY_QUARANTINED' if quarantined else 'MEMORY_RESTORED',
                actor=actor_id, entity_type='project_memory', entity_id=memory_id,
                details={'organization_id': organization_id, 'project_id': project_id,
                         'revision': result['revision'], 'reason': reason}, connection=conn)
            conn.commit()
            return result

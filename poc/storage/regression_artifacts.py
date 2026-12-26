"""Scoped, redacted, SHA-256 verified artifact store with retention and sticky quarantine (R3)."""
from datetime import datetime, timedelta, timezone
import hashlib
import re
import uuid
from typing import Any

from .regression_registry import Conflict, Registry

MAX_ARTIFACT_BYTES = 2 * 1024 * 1024  # 2 MiB per bounded regression artifact
_SECRET_PATTERNS = (
    re.compile(r'(?i)(bearer\s+)[a-z0-9._\-]{12,}'),
    re.compile(r'(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*["\']?[^\s"\']{6,}["\']?'),
    re.compile(r'sk-[a-zA-Z0-9]{16,}'),
)


def redact_bytes(content: bytes) -> bytes:
    """Best-effort bounded UTF-8 secret redaction for textual artifacts."""
    try:
        text = content.decode('utf-8')
    except UnicodeDecodeError:
        return content
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub('[REDACTED]', text)
    return text.encode('utf-8')


class ArtifactsRepository:
    """Tenant-scoped artifact storage enforcing integrity, retention and sticky quarantine."""

    def __init__(self, registry: Registry):
        self.registry = registry
        self.conn = registry.conn
        self.scope = registry.scope
        self.user = registry.user
        self.write_level = registry.write_level

    def store_artifact(
        self,
        run_id: str,
        case_key: str | None,
        attempt_no: int | None,
        kind: str,
        content: bytes,
        *,
        redacted: bool = True,
        retention_days: int = 30,
    ) -> dict[str, Any]:
        if self.write_level < 2:
            raise PermissionError()
        if not isinstance(content, bytes) or len(content) > MAX_ARTIFACT_BYTES:
            raise Conflict()
        run = self.conn.execute(
            'SELECT 1 FROM regression_runs WHERE organization_id=? AND department_id=? AND run_id=?',
            (*self.scope, run_id),
        ).fetchone()
        if not run:
            raise LookupError()
        payload = redact_bytes(content) if redacted else content
        sha = hashlib.sha256(payload).hexdigest()
        artifact_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc)
        retention_until = (now + timedelta(days=max(1, min(retention_days, 365)))).isoformat()
        self.conn.execute(
            """INSERT INTO regression_artifacts (
                artifact_id,run_id,organization_id,department_id,case_key,attempt_no,
                kind,content_sha256,byte_size,redacted,storage_blob,retention_until,created_by,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                artifact_id, run_id, *self.scope, case_key, attempt_no, kind,
                sha, len(payload), 1 if redacted else 0, payload,
                retention_until, self.user, now.isoformat(),
            ),
        )
        return {
            'artifact_id': artifact_id,
            'run_id': run_id,
            'case_key': case_key,
            'attempt_no': attempt_no,
            'kind': kind,
            'content_sha256': sha,
            'byte_size': len(payload),
            'redacted': redacted,
            'retention_until': retention_until,
            'quarantined': False,
        }

    def get_artifact(self, run_id: str, artifact_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            """SELECT * FROM regression_artifacts
               WHERE organization_id=? AND department_id=? AND run_id=? AND artifact_id=?""",
            (*self.scope, run_id, artifact_id),
        ).fetchone()
        if not row:
            raise LookupError()
        if row['quarantined_at'] is not None:
            raise PermissionError('Artifact is quarantined')
        blob = bytes(row['storage_blob'])
        if hashlib.sha256(blob).hexdigest() != row['content_sha256']:
            raise Conflict()
        return {
            'artifact_id': row['artifact_id'],
            'run_id': row['run_id'],
            'case_key': row['case_key'],
            'attempt_no': row['attempt_no'],
            'kind': row['kind'],
            'content_sha256': row['content_sha256'],
            'byte_size': row['byte_size'],
            'redacted': bool(row['redacted']),
            'content': blob,
            'retention_until': row['retention_until'],
            'created_at': row['created_at'],
        }

    def list_artifacts(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT artifact_id,run_id,case_key,attempt_no,kind,content_sha256,
                      byte_size,redacted,retention_until,quarantined_at,created_at
               FROM regression_artifacts
               WHERE organization_id=? AND department_id=? AND run_id=?
               ORDER BY created_at ASC""",
            (*self.scope, run_id),
        ).fetchall()
        return [
            {
                **dict(r),
                'redacted': bool(r['redacted']),
                'quarantined': r['quarantined_at'] is not None,
            }
            for r in rows
        ]

    def quarantine_artifact(self, artifact_id: str, reason: str) -> dict[str, Any]:
        if self.write_level < 3:
            raise PermissionError()
        row = self.conn.execute(
            'SELECT artifact_id FROM regression_artifacts WHERE organization_id=? AND department_id=? AND artifact_id=?',
            (*self.scope, artifact_id),
        ).fetchone()
        if not row:
            raise LookupError()
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """UPDATE regression_artifacts
               SET quarantined_at=COALESCE(quarantined_at, ?), quarantine_reason=?
               WHERE organization_id=? AND department_id=? AND artifact_id=?""",
            (now, reason[:256], *self.scope, artifact_id),
        )
        return {'artifact_id': artifact_id, 'quarantined': True, 'quarantined_at': now, 'reason': reason[:256]}

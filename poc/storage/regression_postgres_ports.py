"""Opt-in RLS-enforced PostgreSQL regression domain ports aligned with PostgresLivePorts."""
from contextlib import contextmanager
from pathlib import Path
import json
import re
import uuid
from typing import Any

from regression.definitions import Suite, canonical, digest
from .configuration_snapshot import MigrationConflict
from .postgres_identity import load_actor

_SCHEMA_PATH = Path(__file__).with_name('regression_postgres_schema.sql')
_NAMESPACE_RE = re.compile(r'^[a-z][a-z0-9_]{0,47}$')
_LEVELS = {'MEMBER': 1, 'OPERATOR': 2, 'MANAGER': 3, 'ORG_ADMIN': 4}


class PostgresRegressionPorts:
    """Tenant-isolated, RLS-enforced PostgreSQL ports for Regression Platform entities."""

    def __init__(self, connect, namespace: str):
        if not isinstance(namespace, str) or not _NAMESPACE_RE.fullmatch(namespace) or namespace == 'public' or namespace.startswith('pg_'):
            raise MigrationConflict('Dedicated PostgreSQL namespace required.')
        self.connect = connect
        self.namespace = namespace

    @contextmanager
    def transaction(self, organization_id: str, department_id: str, actor_id: str, required_level: int):
        from psycopg2 import sql
        if not organization_id or organization_id != organization_id.strip():
            raise MigrationConflict('Explicit exact organization_id required.')
        with self.connect() as connection:
            if connection.autocommit:
                raise MigrationConflict('Atomic PostgreSQL transaction required.')
            with connection.cursor() as cursor:
                cursor.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(self.namespace)))
                cursor.execute("SELECT set_config('app.current_org_id', %s, true)", (organization_id,))
                actor = load_actor(cursor, organization_id, actor_id)
                if not actor:
                    raise PermissionError('Active organization actor required.')
                if actor['role'] != 'ORG_ADMIN':
                    cursor.execute(
                        """SELECT role FROM department_members
                           WHERE organization_id = %s AND department_id = %s AND user_id = %s""",
                        (organization_id, department_id, actor_id),
                    )
                    member = cursor.fetchone()
                    effective = min(_LEVELS.get(actor['role'], 0), _LEVELS.get(member['role'], 0) if member else 0)
                    if effective < required_level:
                        raise PermissionError('Insufficient department role.')
                yield cursor

    def install_schema(self, organization_id: str) -> None:
        from psycopg2 import sql
        ddl = _SCHEMA_PATH.read_text(encoding='utf-8')
        with self.connect() as connection:
            if connection.autocommit:
                raise MigrationConflict('Atomic PostgreSQL transaction required.')
            with connection.cursor() as cursor:
                cursor.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(self.namespace)))
                cursor.execute("SELECT set_config('app.current_org_id', %s, true)", (organization_id,))
                cursor.execute(ddl)

    def save_revision(
        self,
        *,
        organization_id: str,
        department_id: str,
        actor_id: str,
        kind: str,
        definition: dict[str, Any],
        object_id: str | None = None,
        expected_revision: int = 0,
    ) -> dict[str, Any]:
        with self.transaction(organization_id, department_id, actor_id, 3) as cursor:
            if object_id is None:
                if expected_revision != 0:
                    raise ValueError('expected_revision must be 0 for new object')
                object_id = uuid.uuid4().hex
            else:
                cursor.execute(
                    """SELECT COALESCE(MAX(revision), 0) AS rev FROM regression_revisions
                       WHERE organization_id=%s AND department_id=%s AND kind=%s AND object_id=%s""",
                    (organization_id, department_id, kind, object_id),
                )
                row = cursor.fetchone()
                if (row['rev'] if isinstance(row, dict) else row[0]) != expected_revision:
                    raise ValueError('Revision conflict')
            new_rev = expected_revision + 1
            encoded = canonical(definition)
            sha = digest(definition)
            cursor.execute(
                """INSERT INTO regression_revisions (
                    organization_id, department_id, kind, object_id, revision,
                    schema_version, definition_json, definition_sha256, actor_id
                ) VALUES (%s,%s,%s,%s,%s,1,%s,%s,%s)""",
                (organization_id, department_id, kind, object_id, new_rev, encoded, sha, actor_id),
            )
            return {
                'organization_id': organization_id,
                'department_id': department_id,
                'kind': kind,
                'object_id': object_id,
                'revision': new_rev,
                'schema_version': 1,
                'definition': json.loads(encoded),
                'definition_sha256': sha,
                'actor_id': actor_id,
            }

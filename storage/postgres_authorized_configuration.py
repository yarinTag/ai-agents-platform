"""Concrete current-role/policy validation over the existing PostgreSQL store.

    Explicit opt-in configuration v1 only. No archive promotion or application
    wiring. Caller authenticates the personal actor ID; JWT roles are not inputs.
"""
from governance.validation import validate_document

from .postgres_configuration_store import PostgresConfigurationStore
from .postgres_identity import load_actor
from .postgres_policy_view import PostgresPolicyView


class PostgresAuthorizedConfiguration(PostgresConfigurationStore):
    def get_workflow(self, org, workflow_id, *, actor_id, selected_department=None):
        with self.transaction(org) as cursor:
            actor = load_actor(cursor, org, actor_id, selected_department=selected_department)
            cursor.execute('SELECT * FROM workflows WHERE organization_id=%s AND id=%s FOR SHARE',
                           (org, workflow_id))
            row = cursor.fetchone()
            if row is None:
                return None
            actor.require(row['department_id'], 1)
            return dict(row)

    def update_workflow(self, org, workflow_id, expected_revision, changes, *,
                        actor_id, selected_department=None):
        def validator(cursor, current, proposed):
            actor = load_actor(cursor, org, actor_id, selected_department=selected_department)
            actor.require(current['department_id'], 2)
            department = proposed.get('department_id', current['department_id'])
            if department is not None and PostgresPolicyView(cursor, org).row('departments', department) is None:
                raise PermissionError('Workflow department is outside the current organization.')
            actor.require(department, 2)
        return super().update_workflow(org, workflow_id, expected_revision, changes,
            actor_id=actor_id, actor_label=actor_id, validator=validator)

    def save_policy(self, org, scope_type, scope_id, document, expected_revision, *,
                    actor_id, selected_department=None):
        def validator(cursor, previous, proposed):
            actor = load_actor(cursor, org, actor_id, selected_department=selected_department)
            if scope_type == 'department':
                actor.require(scope_id, 3)
            validate_document(PostgresPolicyView(cursor, org), actor, proposed,
                              scope_type, scope_id, previous)
        return super().save_policy(org, scope_type, scope_id, document, expected_revision,
                                   actor_id=actor_id, validator=validator)

    def capture_policies(self, *args, **kwargs):
        raise PermissionError('Configuration-only storage is not an admitted execution authority.')

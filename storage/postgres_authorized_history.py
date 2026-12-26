"""v4 personal archive API binding the correct current validator per operation."""
from .postgres_archive_authority import PostgresArchiveAuthority
from .postgres_operational_history import PostgresOperationalHistory


class PostgresAuthorizedHistory(PostgresOperationalHistory):
    def get_agent(self, org, identifier, *, actor_id, selected_department=None):
        authority = PostgresArchiveAuthority(org, actor_id, selected_department)
        return super().get_agent(org, identifier, validator=authority.agent)

    def get_task(self, org, identifier, *, actor_id, selected_department=None):
        authority = PostgresArchiveAuthority(org, actor_id, selected_department)
        return super().get_task(org, identifier, validator=authority.task)

    def get_execution(self, org, identifier, *, actor_id, selected_department=None):
        authority = PostgresArchiveAuthority(org, actor_id, selected_department)
        return super().get_execution(org, identifier, validator=authority.execution)

    def approval_history(self, org, identifier, *, actor_id, selected_department=None, limit=50):
        authority = PostgresArchiveAuthority(org, actor_id, selected_department)
        return super().approval_history(org, identifier, validator=authority.execution, limit=limit)

    def load_frozen_context(self, org, identifier, *, actor_id, selected_department=None):
        authority = PostgresArchiveAuthority(org, actor_id, selected_department)
        return super().load_frozen_context(org, identifier, validator=authority.frozen_context)

    def get_ingress_event(self, org, identifier, *, actor_id, selected_department=None):
        authority = PostgresArchiveAuthority(org, actor_id, selected_department)
        return super().get_ingress_event(org, identifier, validator=authority.ingress)

    def get_hosted_request(self, org, identifier, *, actor_id, selected_department=None):
        authority = PostgresArchiveAuthority(org, actor_id, selected_department)
        return super().get_hosted_request(org, identifier, validator=authority.budget)

    def get_conversation(self, org, identifier, *, actor_id, selected_department=None):
        authority = PostgresArchiveAuthority(org, actor_id, selected_department)
        return super().get_conversation(org, identifier, validator=authority.conversation)

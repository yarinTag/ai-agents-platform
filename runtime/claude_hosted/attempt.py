"""Host-only lifecycle evidence for one leased shared workspace attempt."""
from dataclasses import dataclass

from storage.shared_workspace_docker import WorkspaceDockerJournal
from .shared_policy import SharedHostedBinding


@dataclass
class HostedWorkspaceAttempt:
    execution_id: str
    organization_id: str
    task_id: str
    binding: SharedHostedBinding
    journal: WorkspaceDockerJournal
    containers: object | None = None
    exit_code: int | None = None
    returned: bool = False

    def stopped(self, claim):
        """Only the exact synchronous dispatch can certify its retired mount."""
        if (claim.execution_id, claim.organization_id, claim.attempt, claim.generation) != (
            self.execution_id, self.organization_id, self.task_id, self.binding.generation
        ):
            return False
        if getattr(claim, 'receipt_id', None) != self.binding.verifier_receipt_id:
            return False
        return self.returned and (self.containers is None or self.containers.cleanup_confirmed)

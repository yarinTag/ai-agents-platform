"""Strict explicit pilot inputs; resource existence/authority is server-validated."""
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator
from workflows.shared_workspace import parse_shared_workspace

Identity = Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$')]


class PilotConfiguration(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True, revalidate_instances='always')

    pilot_id: str = Field(pattern=r'^[a-z][a-z0-9-]{0,63}$')
    department_id: Identity
    connector_id: Identity
    repository: str
    ref: str = Field(min_length=1, max_length=200)
    editor_agent_id: Identity
    publisher_agent_id: Identity

    @model_validator(mode='after')
    def target(self):
        parse_shared_workspace({'version': 1, 'connector_id': self.connector_id,
                                'repository': self.repository, 'ref': self.ref})
        return self

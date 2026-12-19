"""Strict non-executable source-freeze receipts, not deployment acceptance."""
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from governance.sandbox_profile import FrozenContract
from .execution_snapshot import json_value

Sha256 = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]


class FrozenSource(FrozenContract):
    schema_version: Literal[1] = 1
    organization_id: str = Field(min_length=1, max_length=200)
    cutover_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    source_identity_sha256: Sha256
    snapshot_sha256: Sha256
    guards_sha256: Sha256
    excluded_sha256: Sha256
    frozen_by: str = Field(min_length=1, max_length=200)
    frozen_at: int = Field(ge=0)

    def report(self):
        return {**self.model_dump(), 'source_state': 'FROZEN', 'dispatch_allowed': False}


class FrozenWorkflowSource(FrozenSource):
    """Version 2 binds the complete workflow-capability history guard inventory."""
    schema_version: Literal[2] = 2


_SOURCE_PROOF = TypeAdapter(FrozenSource | FrozenWorkflowSource)


def parse_source_proof(value):
    return _SOURCE_PROOF.validate_python(json_value({'proof': value}, 'proof', dict))

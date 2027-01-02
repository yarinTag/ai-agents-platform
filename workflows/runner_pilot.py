"""Operator policy and versioned tool-free workflow contract for isolated admission."""
import hashlib
import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from runner.input_payload import canonical
from runner.models import Identifier
from .dag_approval_config import DagApprovalPolicy
from .runner_admission import configured_runner_profiles, _read_regular_file, _strict_pairs, _reject_constant


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)


class Pilot(Strict):
    version: Literal['runner.v1']
    organization_id: Identifier
    installation: Identifier
    revision: int = Field(ge=1)
    model: Identifier
    max_request_micros: int = Field(gt=0, le=10**10)
    max_output_tokens: int = Field(gt=0, le=65536)
    profiles_sha256: str = Field(pattern='^[a-f0-9]{64}$')
    broker_public_key: str = Field(pattern='^[a-f0-9]{64}$')
    inference_sha256: str = Field(pattern='^[a-f0-9]{64}$')
    artifact_retention_seconds: int | None = Field(default=None, ge=60, le=2592000)


class Settings(Strict):
    execution_backend: Literal['sandbox_runner']
    machine_size: Literal['small','medium','large','Standard','Large','X-Large'] = 'small'
    runner_version: Literal[1]


class Step(Strict):
    key: Identifier
    name: str | None = None
    agent_id: Identifier
    prompt_template: str = Field(min_length=1, max_length=32768)
    publish_artifact: bool = False
    artifact_inputs: list[Identifier] = Field(default_factory=list, max_length=8)
    depends_on: list[Identifier] = Field(default_factory=list, max_length=32)


class ApprovalParams(Strict):
    dag_approval: DagApprovalPolicy


class Barrier(Strict):
    key: Identifier
    name: str | None = None
    agent_id: Identifier | None = None
    depends_on: list[Identifier] = Field(default_factory=list, max_length=32)
    params: ApprovalParams


class Definition(Strict):
    name: str | None = None
    settings: Settings
    steps: list[Step | Barrier] = Field(min_length=1, max_length=32)


def fingerprint(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _strict(raw):
    return json.loads(raw, object_pairs_hook=_strict_pairs, parse_constant=_reject_constant)


def current_policy(org):
    path = os.getenv('PLATFORM_RUNNER_PILOT_CONFIG')
    if not path:
        raise PermissionError('Runner pilot disabled.')
    policy = Pilot.model_validate(_strict(_read_regular_file(Path(path))))
    profiles = configured_runner_profiles()
    if (policy.organization_id != org or policy.installation != profiles.installation or
            policy.profiles_sha256 != fingerprint(profiles.profiles.model_dump(by_alias=True))):
        raise PermissionError('Pilot policy and profiles differ.')
    return policy, profiles


def parse_workflow(raw):
    definition = Definition.model_validate(_strict(raw))
    remaining = {s.key: set(s.depends_on) for s in definition.steps}
    if len(remaining) != len(definition.steps) or any(
            len(set(s.depends_on)) != len(s.depends_on) for s in definition.steps):
        raise ValueError('Duplicate workflow step or dependency.')
    ancestors = {}
    while remaining:
        ready = {k for k, deps in remaining.items() if not deps}
        if not ready:
            raise ValueError('Cyclic or missing dependency.')
        for step in definition.steps:
            if step.key in ready:
                ancestors[step.key] = set(step.depends_on).union(*(ancestors[k] for k in step.depends_on))
        remaining = {k: deps - ready for k, deps in remaining.items() if k not in ready}
    published = {s.key for s in definition.steps if isinstance(s,Step) and s.publish_artifact}
    producers = {s.key:s for s in definition.steps if isinstance(s,Step)}
    for step in definition.steps:
        if isinstance(step,Step):
            keys = set(step.artifact_inputs)
            if len(keys)!=len(step.artifact_inputs) or not keys <= (published & ancestors[step.key]):
                raise ValueError('Only distinct, explicitly published upstream outputs are valid inputs.')
            if step.publish_artifact:
                lineage, pending = set(),list(keys)
                while pending:
                    key = pending.pop()
                    if key not in lineage:
                        if key not in published:
                            raise ValueError('Invalid artifact lineage.')
                        lineage.add(key)
                        pending.extend(producers[key].artifact_inputs)
                # At most two native descriptors per task and one output per upstream producer.
                if 2 + 3*len(lineage)>64:
                    raise ValueError('Artifact source inventory would exceed the lineage bound.')
        if isinstance(step, Barrier):
            policy = step.params.dag_approval
            # A review pauses the whole execution. No concurrent branch may bypass it.
            if (policy.channel_binding_id or policy.summary_step or
                    not any(isinstance(s,Step) and step.key in ancestors[s.key] for s in definition.steps)
                    or any(s.key != step.key and step.key not in ancestors[s.key]
                           and s.key not in ancestors[step.key] for s in definition.steps)):
                raise ValueError('An isolated approval must separate complete execution stages.')
    return definition

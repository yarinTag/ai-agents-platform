"""Closed rubric and score contracts for tool-free workflow evaluation."""
import hashlib
import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')]


class Criterion(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    id: Identifier
    instruction: str = Field(min_length=1, max_length=500)
    weight: int = Field(default=1, ge=1, le=100)


class EvaluationRubric(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    output_steps: list[Identifier] = Field(min_length=1, max_length=6)
    criteria: list[Criterion] = Field(min_length=1, max_length=8)
    automatic_sample_percent: int = Field(default=0, ge=0, le=100)

    @model_validator(mode='after')
    def unique_keys(self):
        if len(set(self.output_steps)) != len(self.output_steps) or len({item.id for item in self.criteria}) != len(self.criteria):
            raise ValueError('Evaluation step and criterion IDs must be unique.')
        if any(not item.instruction.strip() for item in self.criteria):
            raise ValueError('Evaluation criteria need specific instructions.')
        return self

    @property
    def digest(self):
        data = {'version': 1, **self.model_dump(exclude={'automatic_sample_percent'})}
        data['criteria'].sort(key=lambda item: item['id'])
        data['output_steps'] = sorted(self.output_steps)
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    def samples_run(self, execution_id):
        identity = hashlib.sha256(f'{execution_id}:{self.digest}'.encode()).hexdigest()
        return int(identity[:16], 16) % 100 < self.automatic_sample_percent


class CriterionScore(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: Identifier
    score: int = Field(ge=0, le=100)


class JudgeScores(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    scores: list[CriterionScore] = Field(min_length=1, max_length=8)

    def weighted_score(self, rubric):
        scores = {item.id: item.score for item in self.scores}
        if len(scores) != len(self.scores) or scores.keys() != {item.id for item in rubric.criteria}:
            raise ValueError('The judge must score each rubric criterion exactly once.')
        weighted = sum(scores[item.id] * item.weight for item in rubric.criteria)
        return round(weighted / sum(item.weight for item in rubric.criteria), 2), scores

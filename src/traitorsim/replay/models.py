"""Canonical visual replay-plan models compatible with visual-renderer."""

import re
from typing import List, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _require_safe_identifier(value: str) -> str:
    if value in {".", ".."} or _SAFE_IDENTIFIER.fullmatch(value) is None:
        raise ValueError("must be a portable identifier")
    return value


class ReplayScene(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_id: str
    title: str
    prompt: str
    duration_seconds: Literal[5]
    resolution: Literal["768P"]
    aspect_ratio: Literal["16:9"]
    seed: int
    source_event_ids: List[str]

    @field_validator("scene_id")
    @classmethod
    def scene_id_must_be_portable(cls, value: str) -> str:
        return _require_safe_identifier(value)

    @field_validator("seed")
    @classmethod
    def seed_must_be_uint32(cls, value: int) -> int:
        if value < 0 or value >= 2**32:
            raise ValueError("seed must be a nonnegative 32-bit integer")
        return value


class ReplayPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str
    replay_id: str
    max_cost_usd: float = Field(ge=0)
    synthetic_media: Literal[True] = True
    continuity_mode: Literal["independent", "previous-last-frame"] = "independent"
    scenes: List[ReplayScene] = Field(min_length=1, max_length=3)

    @field_validator("project", "replay_id")
    @classmethod
    def identity_must_be_portable(cls, value: str) -> str:
        return _require_safe_identifier(value)

    @model_validator(mode="after")
    def scene_ids_must_be_unique(self) -> "ReplayPlan":
        ids = [scene.scene_id for scene in self.scenes]
        if len(ids) != len(set(ids)):
            raise ValueError("scene_id values must be unique")
        return self

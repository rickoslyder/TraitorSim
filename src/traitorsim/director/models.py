"""Strict private artifact and public CURRENT-frame boundaries (Pydantic v2)."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer

Role = Literal["faithful", "traitor"]
POV = Literal["faithful", "traitor", "omniscient"]
Count = Annotated[int, Field(ge=0)]
Identifier = Annotated[
    str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
]
Phase = Literal[
    "orientation", "deliberation", "vote", "banishment", "turret", "breakfast"
]
EventKind = Literal[
    "session_started",
    "day_started",
    "phase_changed",
    "vote_completed",
    "player_banished",
    "player_murdered",
    "game_ended",
]


class Boundary(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, revalidate_instances="always"
    )


class InputEvent(Boundary):
    session_id: Identifier
    timestamp: str  # Required at file boundary; never used as a clock or exposed.
    type: EventKind
    day: Count
    phase: str
    payload: dict[str, Any]


class RosterPlayer(Boundary):
    id: Identifier
    name: Annotated[str, Field(min_length=1, max_length=80)]
    role: Role | None = None


class SessionPayload(Boundary):
    players: Annotated[list[RosterPlayer], Field(min_length=2)]
    total_players: Count | None = None
    num_traitors: Count | None = None
    rule_set: str | None = None


class TieResolution(Boundary):
    """Explicit recorded draw result; no inferred or reproduced random draw."""

    method: Literal["random_draw"]
    tied_ids: list[Identifier]
    selected_id: Identifier


class VotePayload(Boundary):
    votes: dict[Identifier, Identifier]
    vote_counts: dict[Identifier, Count]
    revote_triggered: bool = False
    random_resolution: bool = False
    winner: Identifier | None = None
    tie_resolution: TieResolution | None = None


class EliminationPayload(Boundary):
    player_id: Identifier
    player_name: str | None = None
    role: Role | None = None
    role_revealed: bool = True


class DayPayload(Boundary):
    day: Count


class PhasePayload(Boundary):
    phase: Literal[
        "initialization",
        "breakfast",
        "mission",
        "social",
        "round_table",
        "roundtable",
        "turret",
        "ended",
        "game_ended",
    ]


class EndPayload(Boundary):
    winner: Role
    survivors: list[str] | None = None  # Existing engine emits names, not IDs.
    prize_pot: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None = None


class Identity(Boundary):
    id: Identifier
    name: str
    seat_index: Count
    palette: str
    portrait_token: str
    source_event_id: str
    layout_status: Literal["editorial"] = "editorial"


class PrivatePlayer(Identity):
    role: Role | None = None


class Elimination(Boundary):
    player_id: Identifier
    source_event_id: str
    kind: Literal["banished", "murdered"]
    revealed_role: Role | None = None


class Vote(Boundary):
    ballots: dict[Identifier, Identifier]
    tallies: dict[Identifier, Count]
    winner: Identifier
    source_event_id: str


class Beat(Boundary):
    id: Phase
    start_ms: Count
    end_ms: Count
    source_event_ids: list[str]
    depends_on: list[Phase]
    scene_template: str
    camera: str
    status: Literal["authoritative", "editorial", "unavailable"]


class AtmosphereSlot(Boundary):
    id: str
    project: Literal["traitorsim"] = "traitorsim"
    prompt: str
    duration_ms: Literal[5000] = 5000
    resolution: Literal["768P"] = "768P"
    aspect_ratio: Literal["16:9"] = "16:9"
    status: Literal["not_rendered"] = "not_rendered"


class AtmosphereBudget(Boundary):
    max_cost_usd: Annotated[float, Field(ge=1.2, le=1.2)] = 1.2
    slots: Annotated[list[AtmosphereSlot], Field(max_length=3)]


class DirectorRound(Boundary):
    """PRIVATE. Never return this object, its dump, or its digest to a browser."""

    schema_version: Literal["director.v1"] = "director.v1"
    private: Literal[True] = True
    session_id: Identifier
    day: Count
    duration_ms: Literal[65000] = 65000
    events: list[InputEvent]
    players: list[PrivatePlayer]
    alive_at_start: list[Identifier]
    prior_eliminations: list[Elimination]
    vote: Vote
    banishment: Elimination
    murder: Elimination
    beats: list[Beat]
    coverage_gaps: list[str]
    atmosphere: AtmosphereBudget


class PublicPlayer(Identity):
    state: Literal["alive", "banished", "murdered"]
    role: Role | None = None
    elimination_source_id: str | None = None
    role_source_id: str | None = None

    @model_serializer(mode="wrap")
    def omit_unrevealed(self, handler):
        return {key: value for key, value in handler(self).items() if value is not None}


class PublicOutcome(Boundary):
    player_id: Identifier
    source_event_id: str


class Breakfast(Boundary):
    label: Literal["Editorial arrival staging (order not recorded)"] = (
        "Editorial arrival staging (order not recorded)"
    )
    pending_ids: list[Identifier]
    arrived_ids: list[Identifier]
    anonymous_staging_step: Count
    staging_note: str


class DirectorFrame(Boundary):
    """Allowlisted current slice. Use model_dump(mode='json', exclude_none=True)."""

    schema_version: Literal["director.frame.v1"] = "director.frame.v1"
    session_id: Identifier
    day: Count
    duration_ms: Literal[65000] = 65000
    time_ms: Annotated[int, Field(ge=0, le=65000)]
    pov: POV
    phase: Phase
    scene_template: str
    camera: str
    scene_status: Literal["authoritative", "editorial", "unavailable"]
    players: list[PublicPlayer]
    messages: list[str]
    vote: Vote | None = None
    banishment: PublicOutcome | None = None
    murder: PublicOutcome | None = None
    breakfast: Breakfast | None = None

    @model_serializer(mode="wrap")
    def omit_unrevealed(self, handler):
        return {key: value for key, value in handler(self).items() if value is not None}

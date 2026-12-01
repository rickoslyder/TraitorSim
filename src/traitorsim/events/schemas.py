"""Typed event and world-projection schemas for the TraitorSim API shim (v1).

These models define the stable HTTP contract consumed by TraitorSim3D (Unreal)
and the web dashboard. See API-CONTRACT.md at the repo root for the full
contract documentation.
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

SCHEMA_VERSION = "v1"


class EventType(str, Enum):
    """Minimum event vocabulary for the append-only game event log."""

    SESSION_STARTED = "session_started"
    DAY_STARTED = "day_started"
    PHASE_CHANGED = "phase_changed"
    PLAYER_BANISHED = "player_banished"
    PLAYER_MURDERED = "player_murdered"
    BALLOT_ROUND_PUBLISHED = "ballot_round_published"
    VOTE_COMPLETED = "vote_completed"
    GAME_ENDED = "game_ended"
    FINALE_STARTED = "finale_started"
    FINALE_DECISION_ROUND_PUBLISHED = "finale_decision_round_published"
    FINALE_BALLOT_ROUND_PUBLISHED = "finale_ballot_round_published"
    FINALIST_BANISHED = "finalist_banished"
    FINALE_ENDED = "finale_ended"
    FINALE_UNRESOLVED = "finale_unresolved"
    ROUNDTABLE_STATEMENT = "roundtable_statement"
    MISSION_COMPLETED = "mission_completed"


class ProjectionPhase(str, Enum):
    """Normalized phase names exposed to external clients."""

    BREAKFAST = "breakfast"
    MISSION = "mission"
    SOCIAL = "social"
    ROUND_TABLE = "round_table"
    TURRET = "turret"
    FINAL_FIREPIT = "final_firepit"
    ENDED = "ended"


# Phase -> location mapping. Location ids follow the WORLD_BIBLE.md
# "Spatial Graph and Castle Layout" section: canon defines Breakfast Hall
# (not a great hall) and the Traitors' Turret (not a tower). The social
# phase has no canonical room, so `drawing_room` is used by convention.
PHASE_LOCATION_MAP: Dict[str, str] = {
    ProjectionPhase.BREAKFAST.value: "breakfast_hall",
    ProjectionPhase.MISSION.value: "castle_grounds",
    ProjectionPhase.SOCIAL.value: "drawing_room",
    ProjectionPhase.ROUND_TABLE.value: "round_table",
    ProjectionPhase.TURRET.value: "traitors_turret",
    ProjectionPhase.FINAL_FIREPIT.value: "round_table",
    ProjectionPhase.ENDED.value: "round_table",
}

# Raw engine/report phase strings (GamePhase enum values plus historical
# spellings seen in exported reports) -> normalized projection phase.
_RAW_PHASE_ALIASES: Dict[str, str] = {
    "initialization": ProjectionPhase.BREAKFAST.value,
    "breakfast": ProjectionPhase.BREAKFAST.value,
    "mission": ProjectionPhase.MISSION.value,
    "social": ProjectionPhase.SOCIAL.value,
    "round_table": ProjectionPhase.ROUND_TABLE.value,
    "roundtable": ProjectionPhase.ROUND_TABLE.value,
    "turret": ProjectionPhase.TURRET.value,
    "final_firepit": ProjectionPhase.FINAL_FIREPIT.value,
    "game_ended": ProjectionPhase.ENDED.value,
    "ended": ProjectionPhase.ENDED.value,
}


def normalize_phase(raw: Any) -> ProjectionPhase:
    """Map an engine GamePhase value or raw report string to a ProjectionPhase.

    Unknown values fall back to BREAKFAST (start-of-day) rather than raising,
    so a schema drift in old reports can never 500 the projection endpoint.
    """
    value = getattr(raw, "value", raw)
    if not isinstance(value, str):
        return ProjectionPhase.BREAKFAST
    normalized = _RAW_PHASE_ALIASES.get(value.strip().lower())
    return ProjectionPhase(normalized) if normalized else ProjectionPhase.BREAKFAST


def location_for_phase(phase: ProjectionPhase) -> str:
    """Return the canonical location id for a projection phase."""
    return PHASE_LOCATION_MAP[phase.value]


def utc_now_iso() -> str:
    """ISO-8601 UTC timestamp used on all emitted events."""
    return datetime.now(timezone.utc).isoformat()


class GameEvent(BaseModel):
    """One entry in the append-only event log (data/sessions/{id}/events.jsonl)."""

    session_id: str
    timestamp: str = Field(default_factory=utc_now_iso)
    type: EventType
    day: int
    phase: str
    payload: Dict[str, Any] = Field(default_factory=dict)


class PlayerProjection(BaseModel):
    """Player entry in a WorldProjection.

    v1 is public: `role_visible` is populated only for public role reveals.
    """

    id: str
    display_name: str
    alive: bool
    seat_index: Optional[int] = None
    role_visible: Optional[str] = None  # "traitor" | "faithful"
    # Additive: station around the fire once the finale has started, else null.
    fire_station_index: Optional[int] = None


class StagingRoomProjection(BaseModel):
    """One room of the season's spatial canon (presentation only)."""

    location_id: str
    label: str
    layout: str
    note: Optional[str] = None


class FireStationProjection(BaseModel):
    """One finalist station around the fire; unit circle, fire at (0, 0)."""

    index: int
    x: float
    y: float
    facing_deg: float


class FireStagingProjection(BaseModel):
    """Fire-of-truth staging. ``stations`` is null until the finale starts."""

    layout_id: str
    participant_mode: str
    site: str
    host_position: str
    stations: Optional[List[FireStationProjection]] = None


class WorldStagingProjection(BaseModel):
    """Additive season presentation/staging block shared with the GM bible.

    Static overlay facts only: never roles, teams, twists or host-only counts.
    """

    ruleset_id: Optional[str] = None
    show_title: Optional[str] = None
    location_name: Optional[str] = None
    location_region: Optional[str] = None
    host: Optional[str] = None
    rooms: List[StagingRoomProjection] = Field(default_factory=list)
    fire: Optional[FireStagingProjection] = None


class WorldProjection(BaseModel):
    """World-state snapshot served at GET /api/sessions/{id}/projection/world."""

    schema_version: str = SCHEMA_VERSION
    session_id: str
    day: int
    phase: ProjectionPhase
    location_id: str
    players: List[PlayerProjection] = Field(default_factory=list)
    prize_pot: float = 0.0
    alive_count: int = 0
    # Additive (v1-compatible): the game's active ruleset profile. Null when the
    # source predates these fields (old snapshots, completed-report fallback).
    ruleset_id: Optional[str] = None
    ruleset_title: Optional[str] = None
    ruleset_currency: Optional[str] = None
    ruleset_fidelity: Optional[Literal["faithful", "approximate"]] = None
    # ``charity``: the pot goes to the winners' chosen charities, not to them.
    ruleset_prize_beneficiary: Optional[Literal["personal", "charity"]] = None
    # Additive: season staging from the overlay (``traitorsim.world.staging``).
    world: Optional[WorldStagingProjection] = None


class ShieldProjectionV2(BaseModel):
    """One allowlisted Shield grant visible to this v2 viewer."""

    grant_id: str
    awarded_day: int
    designated_murder_day: int
    visibility: Literal["public", "private"]
    status: Literal["pending", "consumed", "expired"]


class PlayerProjectionV2(BaseModel):
    """POV-filtered player state; supports zero or many Shield grants."""

    id: str
    display_name: str
    alive: bool
    seat_index: int
    role_visible: Optional[Literal["traitor", "faithful"]] = None
    shields: List[ShieldProjectionV2] = Field(default_factory=list)
    seer_knowledge: List[Dict[str, Any]] = Field(default_factory=list)


class WorldProjectionV2(BaseModel):
    """Default-deny v2 world projection from a private host snapshot."""

    schema_version: Literal["v2"] = "v2"
    session_id: str
    mode: Literal["public", "contestant", "traitor_team", "audience"]
    viewer_id: Optional[str] = None
    day: int
    phase: ProjectionPhase
    location_id: str
    players: List[PlayerProjectionV2] = Field(default_factory=list)
    prize_pot: float = 0.0
    alive_count: int = 0

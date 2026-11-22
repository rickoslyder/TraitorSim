"""Versioned normalized authority boundaries; no engine or renderer imports."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[
    str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
]
Sequence = Annotated[int, Field(ge=1, le=10000)]
RoleName = Literal["faithful", "traitor"]


class Boundary(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, revalidate_instances="always"
    )


class Public(Boundary):
    kind: Literal["public"]


class Recipients(Boundary):
    kind: Literal["recipients"]
    recipient_ids: Annotated[list[Identifier], Field(min_length=1, max_length=64)]


class Join(Boundary):
    player_id: Identifier
    name: Annotated[str, Field(min_length=1, max_length=80)]


class Role(Boundary):
    player_id: Identifier
    role: RoleName


class Banishment(Boundary):
    player_id: Identifier


class Disclosure(Boundary):
    fact_id: Identifier
    audience: Annotated[Public | Recipients, Field(discriminator="kind")]


class RecruitmentOffer(Boundary):
    player_id: Identifier
    offered_role: Literal["traitor"]


class RecruitmentResolution(Boundary):
    player_id: Identifier
    offer_id: Identifier
    decision: Literal["accepted", "refused"]


class RoleChange(Role):
    resolution_id: Identifier


class NightOutcome(Boundary):
    outcome: Literal["no_murder"]


class Protection(Boundary):
    player_id: Identifier
    action: Literal["murder"]
    start_seq: Sequence
    end_seq: Sequence


class Restriction(Boundary):
    player_id: Identifier
    action: Literal["vote", "banish", "murder"]
    start_seq: Sequence
    end_seq: Sequence


class MurderAttempt(Boundary):
    player_id: Identifier


class MurderResolution(Boundary):
    player_id: Identifier
    attempt_id: Identifier
    outcome: Literal["blocked", "successful"]
    protection_id: Identifier | None = None


class EndgameChoice(Boundary):
    player_id: Identifier
    choice: Literal["endgame", "banish_again"]


class EndgameRound(Boundary):
    choices: Annotated[list[EndgameChoice], Field(min_length=1, max_length=64)]


class EndgameResolution(Boundary):
    round_id: Identifier | None = None
    outcome: Literal["end", "banish_again"]


class Terminal(Boundary):
    resolution_id: Identifier
    winner: RoleName
    survivors: Annotated[list[Identifier], Field(min_length=2, max_length=64)]


PAYLOADS = {
    "join": Join,
    "role": Role,
    "banishment": Banishment,
    "disclosure": Disclosure,
    "endgame_round": EndgameRound,
    "endgame_resolution": EndgameResolution,
    "terminal": Terminal,
    "protection": Protection,
    "restriction": Restriction,
    "murder_attempt": MurderAttempt,
    "murder_resolution": MurderResolution,
    "recruitment_offer": RecruitmentOffer,
    "recruitment_resolution": RecruitmentResolution,
    "role_change": RoleChange,
    "night_outcome": NightOutcome,
}


class Event(Boundary):
    event_id: Identifier
    session_id: Identifier
    sequence: Sequence
    kind: Literal[
        "join",
        "role",
        "banishment",
        "disclosure",
        "recruitment_offer",
        "recruitment_resolution",
        "role_change",
        "night_outcome",
        "protection",
        "restriction",
        "murder_attempt",
        "murder_resolution",
        "endgame_round",
        "endgame_resolution",
        "terminal",
    ]
    payload: (
        Join
        | Role
        | Banishment
        | Disclosure
        | RecruitmentOffer
        | RecruitmentResolution
        | RoleChange
        | NightOutcome
        | Protection
        | Restriction
        | MurderAttempt
        | MurderResolution
        | EndgameRound
        | EndgameResolution
        | Terminal
    )

    @model_validator(mode="before")
    @classmethod
    def typed_payload(cls, value):
        if isinstance(value, cls):
            value = value.model_dump()
        if isinstance(value, dict) and value.get("kind") in PAYLOADS:
            value = dict(value)
            value["payload"] = PAYLOADS[value["kind"]].model_validate(
                value.get("payload")
            )
        return value


class Artifact(Boundary):
    schema_version: Literal["director.contract.v1"]
    label: Literal["synthetic conformance", "normalized authority"]
    session_id: Identifier
    possible_players: Annotated[list[Identifier], Field(min_length=2, max_length=64)]
    endgame_rule: Literal["unanimous_or_two"]
    events: Annotated[list[Event], Field(max_length=10000)]

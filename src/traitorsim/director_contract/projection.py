"""Stateless validation and disclosure projection. No I/O or ambient authority."""

import json
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from .models import (
    Artifact,
    Banishment,
    Boundary,
    Disclosure,
    EndgameResolution,
    EndgameRound,
    Event,
    Join,
    MurderAttempt,
    MurderResolution,
    NightOutcome,
    Protection,
    Recipients,
    RecruitmentOffer,
    RecruitmentResolution,
    Restriction,
    Role,
    RoleChange,
    Terminal,
)

T = TypeVar("T", bound=Boundary)


class ContractError(ValueError):
    """Non-secret bounded boundary failure."""


def require(condition: bool) -> None:
    if not condition:
        raise ContractError("invalid contract")


def _plain(value: Any, depth: int = 0) -> Any:
    """Snapshot model fields without trusting serializers that may drop extras."""
    require(depth <= 16)
    if isinstance(value, BaseModel):
        require(not value.__pydantic_extra__)
        require(set(value.__dict__) <= type(value).model_fields.keys())
        return {k: _plain(v, depth + 1) for k, v in value.__dict__.items()}
    if isinstance(value, dict):
        return {k: _plain(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        require(len(value) <= 10000)
        return [_plain(v, depth + 1) for v in value]
    return value


def _fact(seen: dict[str, Event], ref: str | None, cls: type[T]) -> tuple[Event, T]:
    event = seen.get(ref) if ref is not None else None
    if event is None or type(event.payload) is not cls:
        raise ContractError("invalid contract")
    # Exact payload class, not merely a compatible subclass (RoleChange != Role).
    payload = event.payload
    assert isinstance(payload, cls)
    return event, payload


def validate_artifact(value: Artifact | dict) -> Artifact:
    """Rebuild and atomically validate the ENTIRE artifact on every call."""
    try:
        a = Artifact.model_validate(_plain(value))
        require(len(set(a.possible_players)) == len(a.possible_players))
        seen: dict[str, Event] = {}
        joined: set[str] = set()
        alive: set[str] = set()
        roles: dict[str, str] = {}
        resolved: set[str] = set()
        converted: set[str] = set()
        murder_resolved: set[str] = set()
        protections: list[Protection] = []
        restrictions: list[Restriction] = []
        pending_round: str | None = None
        end_resolution: str | None = None
        awaiting_banishment, terminal = False, False
        endgame_started = False

        def eligible(pid: str, action: str, seq: int) -> bool:
            return not any(
                r.player_id == pid
                and r.action == action
                and r.start_seq <= seq <= r.end_seq
                for r in restrictions
            )

        for seq, e in enumerate(a.events, 1):
            require(
                e.sequence == seq
                and e.session_id == a.session_id
                and e.event_id not in seen
            )
            p, k = e.payload, e.kind
            require(not terminal or k == "disclosure")
            require(end_resolution is None or k in ("terminal", "disclosure"))
            require(pending_round is None or k in ("endgame_resolution", "disclosure"))
            require(not awaiting_banishment or k in ("banishment", "disclosure"))
            if endgame_started and len(alive) == 2 and end_resolution is None:
                require(k in ("endgame_resolution", "disclosure"))
            if isinstance(p, Disclosure):
                require(p.fact_id in seen and seen[p.fact_id].kind != "disclosure")
                if isinstance(p.audience, Recipients):
                    ids = p.audience.recipient_ids
                    require(len(ids) == len(set(ids)) and set(ids) <= joined)
            elif isinstance(p, Join):
                require(p.player_id in a.possible_players and p.player_id not in joined)
                joined.add(p.player_id)
                alive.add(p.player_id)
            elif isinstance(p, NightOutcome):
                pass  # Independent authority, never inferred from refusal.
            elif isinstance(p, EndgameRound):
                require(len(alive) > 2)
                endgame_started = True
                ids = [c.player_id for c in p.choices]
                require(
                    len(ids) == len(set(ids))
                    and set(ids) == {pid for pid in alive if eligible(pid, "vote", seq)}
                )
                pending_round = e.event_id
            elif isinstance(p, EndgameResolution):
                if p.round_id is None:
                    require(
                        pending_round is None and len(alive) == 2 and p.outcome == "end"
                    )
                else:
                    require(p.round_id == pending_round)
                    _, round_payload = _fact(seen, p.round_id, EndgameRound)
                    expected = (
                        "end"
                        if all(c.choice == "endgame" for c in round_payload.choices)
                        else "banish_again"
                    )
                    require(p.outcome == expected)
                pending_round = None
                if p.outcome == "end":
                    end_resolution = e.event_id
                else:
                    awaiting_banishment = True
            elif isinstance(p, Terminal):
                require(
                    end_resolution is not None and p.resolution_id == end_resolution
                )
                require(
                    len(p.survivors) == len(set(p.survivors))
                    and set(p.survivors) == alive
                    and alive <= roles.keys()
                )
                expected_winner = (
                    "traitor"
                    if any(roles[pid] == "traitor" for pid in alive)
                    else "faithful"
                )
                require(p.winner == expected_winner)
                terminal = True
            else:
                require(p.player_id in alive)
                if isinstance(p, RoleChange):
                    _, resolution = _fact(seen, p.resolution_id, RecruitmentResolution)
                    require(
                        resolution.player_id == p.player_id
                        and resolution.decision == "accepted"
                    )
                    require(
                        p.resolution_id not in converted
                        and roles.get(p.player_id) == "faithful"
                        and p.role == "traitor"
                    )
                    converted.add(p.resolution_id)
                    roles[p.player_id] = p.role
                elif isinstance(p, Role):
                    require(p.player_id not in roles)
                    roles[p.player_id] = p.role
                elif isinstance(p, Banishment):
                    require(eligible(p.player_id, "banish", seq))
                    alive.remove(p.player_id)
                    awaiting_banishment = False
                elif isinstance(p, (Protection, Restriction)):
                    require(seq <= p.start_seq <= p.end_seq)
                    if isinstance(p, Protection):
                        protections.append(p)
                    else:
                        restrictions.append(p)
                elif isinstance(p, MurderAttempt):
                    require(eligible(p.player_id, "murder", seq))
                elif isinstance(p, MurderResolution):
                    attempt_event, attempt = _fact(seen, p.attempt_id, MurderAttempt)
                    require(
                        attempt.player_id == p.player_id
                        and p.attempt_id not in murder_resolved
                    )
                    require(eligible(p.player_id, "murder", seq))
                    effective = [
                        q
                        for q in protections
                        if q.player_id == p.player_id
                        and q.start_seq <= attempt_event.sequence <= seq <= q.end_seq
                    ]
                    if p.outcome == "blocked":
                        _, grant = _fact(seen, p.protection_id, Protection)
                        require(grant in effective)
                    else:
                        # Timing changes during an attempt are not simulated.
                        # Fail closed rather than declare success through a shield.
                        overlapping = any(
                            q.player_id == p.player_id
                            and q.start_seq <= seq
                            and q.end_seq >= attempt_event.sequence
                            for q in protections
                        )
                        require(p.protection_id is None and not overlapping)
                        alive.remove(p.player_id)
                    murder_resolved.add(p.attempt_id)
                elif isinstance(p, RecruitmentOffer):
                    require(roles.get(p.player_id) == "faithful")
                elif isinstance(p, RecruitmentResolution):
                    _, offer = _fact(seen, p.offer_id, RecruitmentOffer)
                    require(
                        offer.player_id == p.player_id and p.offer_id not in resolved
                    )
                    require(roles.get(p.player_id) == "faithful")
                    resolved.add(p.offer_id)
                else:
                    raise ContractError("invalid contract")
            seen[e.event_id] = e
        return a
    except (ValidationError, TypeError, KeyError, AttributeError, RecursionError):
        raise ContractError("invalid contract") from None


def project(
    value: Artifact | dict,
    through_seq: int,
    view: str = "public",
    viewer_id: str | None = None,
) -> dict:
    """Fresh current knowledge inventory; view selection is NOT authentication."""
    a = validate_artifact(value)
    require(type(through_seq) is int and 0 <= through_seq <= len(a.events))
    require(view in ("public", "player", "omniscient"))
    prefix = a.events[:through_seq]
    joined = {e.payload.player_id for e in prefix if isinstance(e.payload, Join)}
    require(
        (view == "player" and type(viewer_id) is str and viewer_id in joined)
        or (view != "player" and viewer_id is None)
    )
    known: set[str] = set()
    for e in prefix:
        if isinstance(e.payload, Disclosure):
            audience = e.payload.audience
            if audience.kind == "public" or (
                view == "player" and viewer_id in audience.recipient_ids
            ):
                known.add(e.payload.fact_id)
        elif view == "omniscient":
            known.add(e.event_id)
    players: dict[str, dict[str, Any]] = {}
    facts: list[dict[str, Any]] = []
    terminal = None
    for e in prefix:
        if e.event_id not in known:
            continue
        p = e.payload
        if isinstance(p, Join):
            players[p.player_id] = {"id": p.player_id, "name": p.name, "state": "alive"}
        elif isinstance(p, Role):  # Includes explicitly committed RoleChange.
            if p.player_id in players:
                players[p.player_id].update(role=p.role, role_source_id=e.event_id)
        elif isinstance(p, Banishment):
            if p.player_id in players:
                players[p.player_id]["state"] = "banished"
        elif isinstance(p, MurderResolution) and p.outcome == "successful":
            if p.player_id in players:
                players[p.player_id]["state"] = "murdered"
        elif isinstance(p, Restriction) and p.start_seq <= through_seq <= p.end_seq:
            if p.player_id in players:
                actions = players[p.player_id].setdefault("restrictions", [])
                if p.action not in actions:
                    actions.append(p.action)
        # Construct an allowlist, never serialize the private envelope or links.
        data = {
            key: getattr(p, key)
            for key in (
                "player_id",
                "name",
                "role",
                "offered_role",
                "decision",
                "outcome",
                "action",
                "start_seq",
                "end_seq",
            )
            if hasattr(p, key)
        }
        if isinstance(p, EndgameRound):
            data = {
                "choices": [
                    {"player_id": c.player_id, "choice": c.choice} for c in p.choices
                ]
            }
        elif isinstance(p, Terminal):
            data = {"winner": p.winner, "survivors": list(p.survivors)}
            terminal = {
                "source_event_id": e.event_id,
                "winner": p.winner,
                "survivors": list(p.survivors),
            }
        facts.append({"source_event_id": e.event_id, "kind": e.kind, "data": data})
    result = {
        "schema_version": "director.view.v1",
        "session_id": a.session_id,
        "through_seq": through_seq,
        "view": view,
        "players": [players[k] for k in sorted(players)],
        "facts": facts,
    }
    if terminal is not None:
        result["terminal"] = terminal
    return result


def canonical_json(value: dict) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )

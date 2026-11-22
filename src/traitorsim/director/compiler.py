"""Deterministic coarse-log compiler. No engine, clocks, renderers, or providers."""

from collections import Counter
from typing import Literal

from ..events.schemas import GameEvent
from .models import (
    AtmosphereBudget,
    AtmosphereSlot,
    Beat,
    DayPayload,
    DirectorRound,
    Elimination,
    EliminationPayload,
    EndPayload,
    InputEvent,
    PhasePayload,
    Phase,
    PrivatePlayer,
    SessionPayload,
    Vote,
    VotePayload,
)

PALETTE = ("slate", "ochre", "teal", "plum", "copper", "navy")
SCHEDULE: tuple[
    tuple[
        Phase, int, int, str, str, Literal["authoritative", "editorial", "unavailable"]
    ],
    ...,
] = (
    ("orientation", 0, 8000, "round_table", "overhead", "editorial"),
    ("deliberation", 8000, 20000, "round_table", "table_master", "unavailable"),
    ("vote", 20000, 30000, "round_table", "slates", "authoritative"),
    ("banishment", 30000, 38000, "round_table", "portrait", "authoritative"),
    ("turret", 38000, 50000, "traitors_turret", "empty_master", "unavailable"),
    ("breakfast", 50000, 65000, "breakfast_hall", "doorway", "editorial"),
)
PAYLOADS = {
    "session_started": SessionPayload,
    "day_started": DayPayload,
    "phase_changed": PhasePayload,
    "vote_completed": VotePayload,
    "player_banished": EliminationPayload,
    "player_murdered": EliminationPayload,
    "game_ended": EndPayload,
}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _source(session: str, index: int) -> str:
    return f"{session}:event:{index:06d}"


def compile_round(
    events: list[GameEvent], session_id: str, day: int | None = None
) -> DirectorRound:
    """Compile the latest complete day (or exact day) after validating the full log.

    Input order is authoritative; IDs use original zero-based JSONL line index.
    Already-coerced upstream GameEvents cannot recover original JSON types; use
    CLI/InputEvent validation before GameEvent construction for strict raw input.
    """
    _require(type(events) is list and bool(events), "events must be a nonempty list")
    _require(
        all(isinstance(e, GameEvent) for e in events), "expected GameEvent instances"
    )
    records = [InputEvent.model_validate(e.model_dump(mode="json")) for e in events]
    return _compile_records(records, session_id, day)


def _compile_records(
    records: list[InputEvent], session_id: str, day: int | None = None
) -> DirectorRound:
    _require(type(session_id) is str and bool(session_id), "session_id required")
    _require(day is None or (type(day) is int and day >= 0), "invalid day")
    _require(
        bool(records) and {e.session_id for e in records} == {session_id},
        "mixed or missing session",
    )
    records = [InputEvent.model_validate(e.model_dump()) for e in records]
    _require(records[0].type == "session_started", "first event must start session")
    _require(
        sum(e.type == "session_started" for e in records) == 1,
        "duplicate session lifecycle",
    )
    _require(
        [e.day for e in records] == sorted(e.day for e in records), "days out of order"
    )
    payloads = [PAYLOADS[e.type].model_validate(e.payload) for e in records]
    roster = payloads[0]
    assert isinstance(roster, SessionPayload)
    ids = [p.id for p in roster.players]
    _require(len(set(ids)) == len(ids), "duplicate player IDs")
    _require(
        roster.total_players is None or roster.total_players == len(ids),
        "roster count mismatch",
    )
    # Validation only: never enrich roster, source events, or historical projections.
    known_roles = {p.id: p.role for p in roster.players}

    def check_role_count():
        known_t = sum(role == "traitor" for role in known_roles.values())
        unknown = sum(role is None for role in known_roles.values())
        _require(
            roster.num_traitors is None
            or known_t <= roster.num_traitors <= known_t + unknown,
            "traitor count mismatch",
        )
        return known_t

    check_role_count()
    names = {p.id: p.name for p in roster.players}
    alive = set(ids)
    attacker_pools: list[set[str]] = []
    eliminations: list[Elimination] = []
    seen: set[tuple[int, str]] = set()
    votes: dict[int, Vote] = {}
    bans: dict[int, Elimination] = {}
    murders: dict[int, Elimination] = {}
    starts: dict[int, list[str]] = {}
    histories: dict[int, list[Elimination]] = {}
    ended = False
    for index, (event, payload) in enumerate(zip(records, payloads)):
        _require(not ended, "event after game end")
        if event.type in ("vote_completed", "player_banished"):
            _require(
                event.phase in ("round_table", "roundtable"),
                "invalid round-table event phase",
            )
        elif event.type == "player_murdered":
            _require(event.phase == "turret", "invalid murder event phase")
        elif event.type == "game_ended":
            _require(event.phase in ("ended", "game_ended"), "invalid game-end phase")
        key = (event.day, event.type)
        if event.type not in ("phase_changed", "session_started"):
            _require(key not in seen, "duplicate lifecycle event")
            seen.add(key)
        source = _source(session_id, index)
        if isinstance(payload, DayPayload):
            _require(payload.day == event.day, "day payload mismatch")
            _require(event.day not in votes, "day start after vote")
        elif isinstance(payload, PhasePayload):
            _require(payload.phase == event.phase, "phase payload mismatch")
            phase_key = (
                event.day,
                "phase:" + payload.phase.replace("roundtable", "round_table"),
            )
            _require(phase_key not in seen, "duplicate phase lifecycle")
            seen.add(phase_key)
        elif isinstance(payload, VotePayload):
            _require(
                bool(alive) and set(payload.votes) == alive,
                "ballots must cover every living player exactly once",
            )
            _require(
                set(payload.votes.values()) <= alive,
                "unknown or eliminated vote target",
            )
            _require(
                all(voter != target for voter, target in payload.votes.items()),
                "self ballot unsupported",
            )
            _require(
                set(payload.vote_counts) <= alive, "unknown or eliminated tally target"
            )
            actual = Counter(payload.votes.values())
            _require(
                all(payload.vote_counts.get(p, 0) == actual.get(p, 0) for p in alive),
                "ballot/tally mismatch (weighted ballots unsupported)",
            )
            highest = max(actual.values())
            tied = {p for p, n in actual.items() if n == highest}
            if len(tied) > 1:
                resolution = payload.tie_resolution
                _require(
                    resolution is not None, "tie requires explicit verified resolution"
                )
                assert resolution is not None
                _require(
                    payload.random_resolution
                    and set(resolution.tied_ids) == tied
                    and len(resolution.tied_ids) == len(tied)
                    and resolution.selected_id in tied,
                    "incoherent tie resolution",
                )
                winner = resolution.selected_id
            else:
                _require(
                    payload.tie_resolution is None and not payload.random_resolution,
                    "resolution without a tie",
                )
                winner = next(iter(tied))
            _require(
                payload.winner is None or payload.winner == winner, "winner mismatch"
            )
            starts[event.day] = [p for p in ids if p in alive]
            histories[event.day] = list(eliminations)
            votes[event.day] = Vote(
                ballots=dict(payload.votes),
                tallies=dict(payload.vote_counts),
                winner=winner,
                source_event_id=source,
            )
        elif isinstance(payload, EliminationPayload):
            player = payload.player_id
            _require(player in alive, "unknown or already eliminated player")
            _require(
                payload.player_name is None or payload.player_name == names[player],
                "elimination name mismatch",
            )
            _require(
                payload.role is None
                or known_roles[player] is None
                or payload.role == known_roles[player],
                "inconsistent role",
            )
            if payload.role is not None:
                known_roles[player] = payload.role
            check_role_count()
            if event.type == "player_banished":
                _require(
                    event.day in votes and event.day not in murders,
                    "banishment must follow vote",
                )
                _require(
                    votes[event.day].winner == player,
                    "banishment does not match vote winner",
                )
                kind = "banished"
                role = payload.role if payload.role_revealed else None
            else:
                _require(event.day in bans, "murder must follow banishment")
                _require(
                    known_roles[player] != "traitor" and payload.role != "traitor",
                    "cannot murder a verified traitor",
                )
                known_roles[player] = "faithful"
                check_role_count()
                attacker_pools.append(alive - {player})
                kind = "murdered"
                role = (
                    None  # Never infer role from murder or retroactively enrich roster.
                )
            elimination = Elimination(
                player_id=player, source_event_id=source, kind=kind, revealed_role=role
            )
            (bans if kind == "banished" else murders)[event.day] = elimination
            alive.remove(player)
            eliminations.append(elimination)
        elif isinstance(payload, EndPayload):
            if payload.survivors is not None:
                _require(
                    Counter(payload.survivors) == Counter(names[p] for p in alive),
                    "game-end survivor mismatch",
                )
            roles = [known_roles[p] for p in alive]
            _require(
                not (payload.winner == "faithful" and "traitor" in roles),
                "incoherent faithful winner",
            )
            _require(
                not (
                    payload.winner == "traitor"
                    and None not in roles
                    and "traitor" not in roles
                ),
                "incoherent traitor winner",
            )
            ended = True
    # Later evidence must also leave earlier murders possible. These living sets
    # are nested (no recruitment/resurrection), so a possible attacker in the
    # smallest unsatisfied pool can satisfy every larger pool in the same world.
    known_t = check_role_count()
    budget = roster.num_traitors is None or known_t < roster.num_traitors
    for pool in attacker_pools:
        _require(
            any(known_roles[p] == "traitor" for p in pool)
            or (budget and any(known_roles[p] is None for p in pool)),
            "no possible living traitor to murder",
        )
    complete = sorted(set(votes) & set(bans) & set(murders))
    _require(bool(complete), "no complete vote -> banish -> murder round")
    selected = complete[-1] if day is None else day
    _require(selected in complete, "selected day is not a complete round")
    _require(
        len(starts[selected]) >= 3,
        "single-candidate breakfast cannot preserve uncertainty",
    )
    # Public identities are generated only from roster position, never role/outcome.
    players = [
        PrivatePlayer(
            id=p.id,
            name=p.name,
            role=p.role,
            seat_index=i,
            palette=PALETTE[i % len(PALETTE)],
            portrait_token=f"portrait-{i:03d}",
            source_event_id=_source(session_id, 0),
        )
        for i, p in enumerate(roster.players)
    ]
    source_lists = [
        [_source(session_id, 0)],
        [],
        [votes[selected].source_event_id],
        [bans[selected].source_event_id],
        [murders[selected].source_event_id],
        [murders[selected].source_event_id],
    ]
    beats = [
        Beat(
            id=spec[0],
            start_ms=spec[1],
            end_ms=spec[2],
            scene_template=spec[3],
            camera=spec[4],
            status=spec[5],
            source_event_ids=source_lists[i],
            depends_on=[] if i == 0 else [SCHEDULE[i - 1][0]],
        )
        for i, spec in enumerate(SCHEDULE)
    ]
    gaps = [
        "Individual accusations not recorded",
        "Traitor discussion not recorded",
        "Murder candidate shortlist not recorded",
        "Breakfast arrival order not recorded",
        "Seat layout and portraits are editorial",
    ]
    if any(p.role is None for p in players):
        gaps.append("Some initial roles not recorded; no role inference")
    if bans[selected].revealed_role is None:
        gaps.append("Banishment role not publicly recorded")
    slots = [
        AtmosphereSlot(
            id=f"atmosphere-{i}",
            prompt=(
                f"Empty fictional Scottish gothic castle {location}. Soft ambient light and slow camera drift. "
                "Atmosphere only; no people, portraits, names, writing, text, symbols, ballots, "
                "outcomes, or state-changing action."
            ),
        )
        for i, location in enumerate(
            ("corridor", "stone stairwell", "breakfast hall"), 1
        )
    ]
    return DirectorRound(
        session_id=session_id,
        day=selected,
        events=records,
        players=players,
        alive_at_start=starts[selected],
        prior_eliminations=histories[selected],
        vote=votes[selected],
        banishment=bans[selected],
        murder=murders[selected],
        beats=beats,
        coverage_gaps=gaps,
        atmosphere=AtmosphereBudget(slots=slots),
    )


def validate_round(round: DirectorRound) -> DirectorRound:
    """Recompile untrusted on-disk artifacts; reject forged/stale derived fields."""
    checked = DirectorRound.model_validate(round.model_dump())
    canonical = _compile_records(checked.events, checked.session_id, checked.day)
    _require(checked == canonical, "artifact differs from validated source compilation")
    return canonical

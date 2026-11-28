"""Pure zero-I/O functional core for TraitorSim game rules and state transitions.

This module is the single canonical owner of:
- Finite game phase transition rules (VALID_PHASE_TRANSITIONS)
- Role & liveness action eligibility table (ROLE_PHASE_ACTIONS)
- Win-condition partition logic (evaluate_win_outcome / evaluate_win_condition)
- Weighted voting tally & tie detection (tally_votes)
- Elimination outcome types (BanishmentStatus, MurderStatus)

The finite tables defined here are exported directly to Lean 4 via
``scripts/export_state_tables.py`` and mechanically verified with ``decide``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Iterable, Mapping, Optional, Sequence, Set, Tuple, TYPE_CHECKING

from .enums import GamePhase, Role

if TYPE_CHECKING:
    from .game_state import Player


class InvalidPhaseTransitionError(ValueError):
    """Raised when an engine attempts an illegal GamePhase transition."""

    def __init__(self, current: GamePhase, target: GamePhase) -> None:
        self.current = current
        self.target = target
        allowed = ", ".join(p.value for p in VALID_PHASE_TRANSITIONS.get(current, ()))
        super().__init__(
            f"Invalid phase transition: {current.value} -> {target.value} "
            f"(allowed: [{allowed}])"
        )


class ActionKind(str, Enum):
    """Discrete player actions gated by phase, role, and liveness."""

    REFLECT = "reflect"
    DO_MISSION = "do_mission"
    USE_SEER = "use_seer"
    CAST_VOTE = "cast_vote"
    VOTE_TO_END = "vote_to_end"
    CHOOSE_MURDER = "choose_murder"
    RECRUIT = "recruit"


class WinOutcome(str, Enum):
    """Exhaustive, mutually disjoint win-condition partition."""

    ONGOING = "ongoing"
    FAITHFUL_WIN = "faithful_win"
    TRAITOR_WIN = "traitor_win"
    NO_SURVIVORS = "no_survivors"


class BanishmentStatus(str, Enum):
    """Outcome of attempting to banish a player at Round Table."""

    BANISHED = "banished"
    BLOCKED_BY_SHIELD = "blocked_by_shield"
    INVALID_TARGET = "invalid_target"
    ALREADY_DEAD = "already_dead"


class MurderStatus(str, Enum):
    """Outcome of attempting to murder a player during Turret or Ultimatum."""

    MURDERED = "murdered"
    BLOCKED_BY_SHIELD = "blocked_by_shield"
    INVALID_TARGET = "invalid_target"
    ALREADY_DEAD = "already_dead"
    TARGET_IS_TRAITOR = "target_is_traitor"


# =============================================================================
# Canonical Finite Phase Transition Table
# =============================================================================
# Every non-terminal phase has at least one outgoing transition, no self-loops,
# INIT has no incoming transitions, and ENDED is strictly absorbing.
VALID_PHASE_TRANSITIONS: Dict[GamePhase, Tuple[GamePhase, ...]] = {
    GamePhase.INIT: (GamePhase.BREAKFAST, GamePhase.MISSION, GamePhase.ENDED),
    GamePhase.BREAKFAST: (GamePhase.MISSION, GamePhase.ENDED),
    GamePhase.MISSION: (GamePhase.SOCIAL, GamePhase.ENDED),
    GamePhase.SOCIAL: (GamePhase.ROUNDTABLE, GamePhase.ENDED),
    GamePhase.ROUNDTABLE: (GamePhase.TURRET, GamePhase.ENDED),
    GamePhase.TURRET: (GamePhase.BREAKFAST, GamePhase.ENDED),
    GamePhase.ENDED: (),
}


def can_transition_phase(current: GamePhase, target: GamePhase) -> bool:
    """Return True iff transitioning ``current -> target`` is legal."""
    return target in VALID_PHASE_TRANSITIONS.get(current, ())


def transition_phase(current: GamePhase, target: GamePhase) -> GamePhase:
    """Validate and return the next phase, raising on illegal transitions."""
    if not can_transition_phase(current, target):
        raise InvalidPhaseTransitionError(current, target)
    return target


# =============================================================================
# Canonical Role / Phase / Liveness Action Eligibility Table
# =============================================================================
ROLE_PHASE_ACTIONS: Dict[Tuple[GamePhase, Role, bool], Tuple[ActionKind, ...]] = {
    # INIT: setup only, no player actions
    (GamePhase.INIT, Role.FAITHFUL, True): (),
    (GamePhase.INIT, Role.FAITHFUL, False): (),
    (GamePhase.INIT, Role.TRAITOR, True): (),
    (GamePhase.INIT, Role.TRAITOR, False): (),
    # BREAKFAST: alive players reflect on overnight events
    (GamePhase.BREAKFAST, Role.FAITHFUL, True): (ActionKind.REFLECT,),
    (GamePhase.BREAKFAST, Role.FAITHFUL, False): (),
    (GamePhase.BREAKFAST, Role.TRAITOR, True): (ActionKind.REFLECT,),
    (GamePhase.BREAKFAST, Role.TRAITOR, False): (),
    # MISSION: alive players participate in mission & reflect
    (GamePhase.MISSION, Role.FAITHFUL, True): (ActionKind.DO_MISSION, ActionKind.REFLECT),
    (GamePhase.MISSION, Role.FAITHFUL, False): (),
    (GamePhase.MISSION, Role.TRAITOR, True): (ActionKind.DO_MISSION, ActionKind.REFLECT),
    (GamePhase.MISSION, Role.TRAITOR, False): (),
    # SOCIAL: alive players reflect and (if holding Seer) may use Seer power
    (GamePhase.SOCIAL, Role.FAITHFUL, True): (ActionKind.REFLECT, ActionKind.USE_SEER),
    (GamePhase.SOCIAL, Role.FAITHFUL, False): (),
    (GamePhase.SOCIAL, Role.TRAITOR, True): (ActionKind.REFLECT, ActionKind.USE_SEER),
    (GamePhase.SOCIAL, Role.TRAITOR, False): (),
    # ROUNDTABLE: alive players vote, vote-to-end in endgame, and reflect
    (GamePhase.ROUNDTABLE, Role.FAITHFUL, True): (
        ActionKind.CAST_VOTE,
        ActionKind.VOTE_TO_END,
        ActionKind.REFLECT,
    ),
    (GamePhase.ROUNDTABLE, Role.FAITHFUL, False): (),
    (GamePhase.ROUNDTABLE, Role.TRAITOR, True): (
        ActionKind.CAST_VOTE,
        ActionKind.VOTE_TO_END,
        ActionKind.REFLECT,
    ),
    (GamePhase.ROUNDTABLE, Role.TRAITOR, False): (),
    # TURRET: ONLY alive Traitors may murder or recruit
    (GamePhase.TURRET, Role.FAITHFUL, True): (),
    (GamePhase.TURRET, Role.FAITHFUL, False): (),
    (GamePhase.TURRET, Role.TRAITOR, True): (ActionKind.CHOOSE_MURDER, ActionKind.RECRUIT),
    (GamePhase.TURRET, Role.TRAITOR, False): (),
    # ENDED: terminal state, no player actions
    (GamePhase.ENDED, Role.FAITHFUL, True): (),
    (GamePhase.ENDED, Role.FAITHFUL, False): (),
    (GamePhase.ENDED, Role.TRAITOR, True): (),
    (GamePhase.ENDED, Role.TRAITOR, False): (),
}


def is_action_eligible(
    phase: GamePhase,
    role: Role,
    alive: bool,
    action: ActionKind,
) -> bool:
    """Return True iff a player with ``(role, alive)`` may execute ``action`` in ``phase``."""
    return action in ROLE_PHASE_ACTIONS.get((phase, role, alive), ())


# =============================================================================
# Canonical Win-Condition Partition
# =============================================================================
def evaluate_win_outcome(alive_faithful: int, alive_traitors: int) -> WinOutcome:
    """Classify ``(alive_faithful, alive_traitors)`` into an exhaustive, disjoint WinOutcome."""
    if alive_faithful < 0 or alive_traitors < 0:
        raise ValueError(
            f"Player counts must be non-negative: faithful={alive_faithful}, traitors={alive_traitors}"
        )
    if alive_faithful == 0 and alive_traitors == 0:
        return WinOutcome.NO_SURVIVORS
    if alive_traitors == 0:
        return WinOutcome.FAITHFUL_WIN
    if alive_traitors >= alive_faithful:
        return WinOutcome.TRAITOR_WIN
    return WinOutcome.ONGOING


def evaluate_win_condition(alive_faithful: int, alive_traitors: int) -> Optional[Role]:
    """Return winning ``Role`` or ``None`` if game is ongoing (or no survivors)."""
    outcome = evaluate_win_outcome(alive_faithful, alive_traitors)
    if outcome == WinOutcome.FAITHFUL_WIN:
        return Role.FAITHFUL
    if outcome == WinOutcome.TRAITOR_WIN:
        return Role.TRAITOR
    return None


# =============================================================================
# Pure Voting Tally & Tie Detection
# =============================================================================
@dataclass(frozen=True)
class VoteTallyResult:
    """Immutable result of tallying a Round Table vote."""

    counts: Dict[str, int]
    top_candidates: Tuple[str, ...]
    is_tie: bool
    winner_id: Optional[str]
    dagger_voters: Tuple[str, ...]
    ignored_votes: Tuple[Tuple[str, str], ...]


def tally_votes(
    votes: Mapping[str, str],
    players: Sequence["Player"],
    *,
    allowed_targets: Optional[Set[str]] = None,
    apply_dagger: bool = True,
) -> VoteTallyResult:
    """Pure weighted vote tally with Dagger double-vote & liveness validation.

    Only votes cast by alive players for alive (and optionally allowed) targets
    are counted. Invalid votes are recorded in ``ignored_votes`` rather than
    corrupting elimination targets.
    """
    by_id = {p.id: p for p in players}
    counts: Dict[str, int] = {}
    dagger_voters: list[str] = []
    ignored: list[Tuple[str, str]] = []

    for voter_id, target_id in votes.items():
        voter = by_id.get(voter_id)
        target = by_id.get(target_id)
        if not voter or not voter.alive:
            ignored.append((voter_id, target_id))
            continue
        if not target or not target.alive:
            ignored.append((voter_id, target_id))
            continue
        if allowed_targets is not None and target_id not in allowed_targets:
            ignored.append((voter_id, target_id))
            continue

        has_dagger = apply_dagger and bool(getattr(voter, "has_dagger", False))
        weight = 2 if has_dagger else 1
        if has_dagger:
            dagger_voters.append(voter_id)
        counts[target_id] = counts.get(target_id, 0) + weight

    if not counts:
        return VoteTallyResult(
            counts={},
            top_candidates=(),
            is_tie=False,
            winner_id=None,
            dagger_voters=tuple(dagger_voters),
            ignored_votes=tuple(ignored),
        )

    max_votes = max(counts.values())
    top = tuple(pid for pid, cnt in counts.items() if cnt == max_votes)
    is_tie = len(top) > 1
    return VoteTallyResult(
        counts=counts,
        top_candidates=top,
        is_tie=is_tie,
        winner_id=None if is_tie else top[0],
        dagger_voters=tuple(dagger_voters),
        ignored_votes=tuple(ignored),
    )


def countback_candidates(
    tied_ids: Sequence[str],
    vote_history: Iterable[Mapping[str, object]],
) -> Tuple[str, ...]:
    """Return subset of ``tied_ids`` with highest cumulative votes across history.

    Supports both ``{voter_id: target_id}`` and ``{"day": N, "votes": {...}}``
    vote_history entries.
    """
    if not tied_ids:
        return ()

    tied_set = set(tied_ids)
    cumulative: Dict[str, int] = {pid: 0 for pid in tied_ids}

    for record in vote_history:
        votes_map = record.get("votes", record) if isinstance(record, Mapping) else {}
        if not isinstance(votes_map, Mapping):
            continue
        for _voter_id, target_id in votes_map.items():
            if isinstance(target_id, str) and target_id in tied_set:
                cumulative[target_id] += 1

    max_cum = max(cumulative.values())
    return tuple(pid for pid in tied_ids if cumulative[pid] == max_cum)

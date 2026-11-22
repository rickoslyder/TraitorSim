"""Serializable UK S3 lifecycle phase-graph cursor (canon L1).

Pure data + transition rules. No I/O, time, random, or engine side effects.
The executable cursor starts after pre-game boundaries are already resolved.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, FrozenSet, Mapping, Optional, Sequence, Tuple

CURSOR_SCHEMA_VERSION = 1
UK_S3_GRAPH_POLICY_ID = "uk_s3_lifecycle"
UK_S3_GRAPH_POLICY_VERSION = "1.0.0"
UK_S3_RULESET_ID = "uk_s3"
UK_S3_RULESET_VERSION = "1.0.0"

PRE_CURSOR_RESOLVED: Tuple[str, ...] = (
    "opening_train_twist",
    "host_role_selection",
)

OPENING_EXECUTABLE: Tuple[str, ...] = (
    "DAY_START",
    "OPENING_MISSION",
    "TURRET",
)

NORMAL_EXECUTABLE: Tuple[str, ...] = (
    "DAY_START",
    "BREAKFAST",
    "MISSION",
    "PUBLIC_SOCIAL_DELIBERATION",
    "ROUND_TABLE",
    "TURRET",
)

OPENING_LEN = len(OPENING_EXECUTABLE)  # 3
NORMAL_LEN = len(NORMAL_EXECUTABLE)  # 6


class PhaseNode(str, Enum):
    DAY_START = "DAY_START"
    OPENING_MISSION = "OPENING_MISSION"
    BREAKFAST = "BREAKFAST"
    MISSION = "MISSION"
    PUBLIC_SOCIAL_DELIBERATION = "PUBLIC_SOCIAL_DELIBERATION"
    ROUND_TABLE = "ROUND_TABLE"
    TURRET = "TURRET"
    FINAL_FIREPIT = "FINAL_FIREPIT"
    MAX_DAYS_UNRESOLVED = "MAX_DAYS_UNRESOLVED"
    GAME_END = "GAME_END"


class CursorStatus(str, Enum):
    READY = "ready"
    COMPLETED = "completed"
    UNRESOLVED = "unresolved"
    FAILED = "failed"


_EXECUTABLE_NODES: FrozenSet[str] = frozenset(node.value for node in PhaseNode)
_TERMINAL_STATUSES: FrozenSet[str] = frozenset(
    {
        CursorStatus.COMPLETED.value,
        CursorStatus.UNRESOLVED.value,
        CursorStatus.FAILED.value,
    }
)

_CURSOR_KEYS: FrozenSet[str] = frozenset(
    {
        "schema_version",
        "ruleset_id",
        "ruleset_version",
        "graph_policy_id",
        "graph_policy_version",
        "day",
        "next_node",
        "completed_step_count",
        "status",
        "pre_cursor_resolved",
    }
)


class PhaseGraphError(ValueError):
    """Fail-closed validation or illegal transition."""


@dataclass(frozen=True)
class PhaseCursor:
    """Strict, JSON-safe lifecycle cursor."""

    schema_version: int
    ruleset_id: str
    ruleset_version: str
    graph_policy_id: str
    graph_policy_version: str
    day: int
    next_node: str
    completed_step_count: int
    status: str
    pre_cursor_resolved: Tuple[str, ...] = PRE_CURSOR_RESOLVED

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "ruleset_id": self.ruleset_id,
            "ruleset_version": self.ruleset_version,
            "graph_policy_id": self.graph_policy_id,
            "graph_policy_version": self.graph_policy_version,
            "day": self.day,
            "next_node": self.next_node,
            "completed_step_count": self.completed_step_count,
            "status": self.status,
            "pre_cursor_resolved": list(self.pre_cursor_resolved),
        }


def expected_opening_sequence() -> Tuple[str, ...]:
    return OPENING_EXECUTABLE


def expected_normal_sequence() -> Tuple[str, ...]:
    return NORMAL_EXECUTABLE


def initial_cursor(
    *,
    ruleset_id: str = UK_S3_RULESET_ID,
    ruleset_version: str = UK_S3_RULESET_VERSION,
    graph_policy_id: str = UK_S3_GRAPH_POLICY_ID,
    graph_policy_version: str = UK_S3_GRAPH_POLICY_VERSION,
    day: int = 1,
) -> PhaseCursor:
    """Cursor immediately after session start / role init."""
    cursor = PhaseCursor(
        schema_version=CURSOR_SCHEMA_VERSION,
        ruleset_id=ruleset_id,
        ruleset_version=ruleset_version,
        graph_policy_id=graph_policy_id,
        graph_policy_version=graph_policy_version,
        day=day,
        next_node=PhaseNode.DAY_START.value,
        completed_step_count=0,
        status=CursorStatus.READY.value,
        pre_cursor_resolved=PRE_CURSOR_RESOLVED,
    )
    validate_cursor(
        cursor.to_dict(),
        expected_ruleset_id=ruleset_id,
        expected_ruleset_version=ruleset_version,
    )
    return cursor


def _steps_at_day_start(day: int) -> int:
    """Completed steps when READY at DAY_START for the given day."""
    if day == 1:
        return 0
    # Opening (3) + (day-2) full normal days (6 each).
    return OPENING_LEN + (day - 2) * NORMAL_LEN


def _steps_after_turret(day: int) -> int:
    """Completed steps immediately after TURRET succeeds on ``day``."""
    if day == 1:
        return OPENING_LEN
    return OPENING_LEN + (day - 1) * NORMAL_LEN


def _ready_step_matches(day: int, next_node: str, completed: int) -> bool:
    """True iff (day, next_node, completed) is a READY position on the graph."""
    if day < 1 or completed < 0:
        return False

    # Day-1 opening executable positions.
    if day == 1 and next_node in OPENING_EXECUTABLE:
        return completed == OPENING_EXECUTABLE.index(next_node)

    # Opening no-murder: after OPENING_MISSION -> FINAL_FIREPIT (steps=2).
    if (
        day == 1
        and next_node == PhaseNode.FINAL_FIREPIT.value
        and completed == 2
    ):
        return True

    # Normal-day executable positions (day >= 2).
    if day >= 2 and next_node in NORMAL_EXECUTABLE:
        idx = NORMAL_EXECUTABLE.index(next_node)
        return completed == _steps_at_day_start(day) + idx

    # After ROUND_TABLE with no-murder final -> FINAL_FIREPIT (day >= 2).
    # RT is index 4; after completing it, steps = day_start + 5.
    if day >= 2 and next_node == PhaseNode.FINAL_FIREPIT.value:
        return completed == _steps_at_day_start(day) + 5

    # MAX_DAYS_UNRESOLVED READY: produced after TURRET when next_day > max_days.
    if next_node == PhaseNode.MAX_DAYS_UNRESOLVED.value:
        return completed == _steps_after_turret(day)

    # GAME_END READY: entered after a winner (or firepit) boundary completes.
    if next_node == PhaseNode.GAME_END.value:
        return completed in _game_end_ready_step_counts(day)

    return False


def _game_end_ready_step_counts(day: int) -> FrozenSet[int]:
    """Possible completed_step_count values when READY at GAME_END on ``day``.

    Authoritative terminalization is FINAL_FIREPIT → GAME_END only (plus the
    separate MAX_DAYS_UNRESOLVED path). Early breakfast/round-table/turret
    arithmetic winners are non-canon and must not appear here.
    """
    counts: set[int] = set()
    if day == 1:
        # After FINAL_FIREPIT from opening no-murder (ready at steps=2 → complete): 3.
        counts.add(3)
        return frozenset(counts)

    base = _steps_at_day_start(day)
    # After FINAL_FIREPIT (entered at base+5 after ROUND_TABLE+no-murder): base+6.
    counts.add(base + 6)
    return frozenset(counts)


def is_cursor_graph_reachable(
    *,
    day: int,
    next_node: str,
    completed_step_count: int,
    status: str,
) -> bool:
    """Deterministic reachability from opening len 3 + normal day len 6."""
    if status == CursorStatus.READY.value:
        return _ready_step_matches(day, next_node, completed_step_count)

    if status == CursorStatus.FAILED.value:
        # Failure freezes a previously READY executable node.
        return _ready_step_matches(day, next_node, completed_step_count)

    if status == CursorStatus.COMPLETED.value:
        # COMPLETED only after successful GAME_END.
        if next_node != PhaseNode.GAME_END.value:
            return False
        # completed = game_end_ready_steps + 1
        return (completed_step_count - 1) in _game_end_ready_step_counts(day)

    if status == CursorStatus.UNRESOLVED.value:
        if next_node != PhaseNode.MAX_DAYS_UNRESOLVED.value:
            return False
        # Ready at MAX_DAYS had steps S; completing bumps to S+1.
        return completed_step_count == _steps_after_turret(day) + 1

    return False


def assert_cursor_allowed_for_max_days(
    cursor: PhaseCursor, max_days: int
) -> None:
    """Engine-bound check: READY day may not exceed max_days except the
    exact graph-produced MAX_DAYS_UNRESOLVED boundary (day == max_days).
    """
    if type(max_days) is not int or max_days < 1:
        raise PhaseGraphError("max_days must be a positive integer")
    if cursor.status != CursorStatus.READY.value:
        # Terminal/failed cursors are validated structurally only.
        return
    if cursor.day < 1:
        raise PhaseGraphError("day must be a positive integer")
    if cursor.day > max_days:
        raise PhaseGraphError(
            f"cursor day {cursor.day} exceeds max_days {max_days}"
        )
    if cursor.next_node == PhaseNode.MAX_DAYS_UNRESOLVED.value:
        # Graph produces this only when the finished day equals max_days.
        if cursor.day != max_days:
            raise PhaseGraphError(
                "MAX_DAYS_UNRESOLVED boundary day must equal max_days "
                f"({cursor.day} != {max_days})"
            )
        return
    # READY past the last playable day in a non-boundary node is illegal.
    # Day == max_days is still playable (that day's phases). day > max_days
    # already rejected above.


def validate_cursor(
    data: object,
    *,
    expected_ruleset_id: str = UK_S3_RULESET_ID,
    expected_ruleset_version: str = UK_S3_RULESET_VERSION,
    expected_graph_policy_id: str = UK_S3_GRAPH_POLICY_ID,
    expected_graph_policy_version: str = UK_S3_GRAPH_POLICY_VERSION,
    max_days: Optional[int] = None,
) -> PhaseCursor:
    """Strict restore: reject unknown fields and illegal values."""
    if not isinstance(data, Mapping):
        raise PhaseGraphError("cursor must be an object")
    keys = set(data.keys())
    unknown = keys - _CURSOR_KEYS
    if unknown:
        raise PhaseGraphError(f"cursor has unknown fields: {sorted(unknown)}")
    missing = _CURSOR_KEYS - keys
    if missing:
        raise PhaseGraphError(f"cursor missing fields: {sorted(missing)}")

    schema_version = data["schema_version"]
    if type(schema_version) is not int or schema_version != CURSOR_SCHEMA_VERSION:
        raise PhaseGraphError("cursor schema_version must be integer 1")

    ruleset_id = data["ruleset_id"]
    ruleset_version = data["ruleset_version"]
    graph_policy_id = data["graph_policy_id"]
    graph_policy_version = data["graph_policy_version"]
    if not isinstance(ruleset_id, str) or not ruleset_id:
        raise PhaseGraphError("ruleset_id must be a non-empty string")
    if not isinstance(ruleset_version, str) or not ruleset_version:
        raise PhaseGraphError("ruleset_version must be a non-empty string")
    if not isinstance(graph_policy_id, str) or not graph_policy_id:
        raise PhaseGraphError("graph_policy_id must be a non-empty string")
    if not isinstance(graph_policy_version, str) or not graph_policy_version:
        raise PhaseGraphError("graph_policy_version must be a non-empty string")
    if ruleset_id != expected_ruleset_id:
        raise PhaseGraphError(
            f"ruleset mismatch: {ruleset_id!r} != {expected_ruleset_id!r}"
        )
    if ruleset_version != expected_ruleset_version:
        raise PhaseGraphError(
            f"ruleset version mismatch: {ruleset_version!r} != {expected_ruleset_version!r}"
        )
    if graph_policy_id != expected_graph_policy_id:
        raise PhaseGraphError(
            f"graph policy mismatch: {graph_policy_id!r} != {expected_graph_policy_id!r}"
        )
    if graph_policy_version != expected_graph_policy_version:
        raise PhaseGraphError(
            "graph policy version mismatch: "
            f"{graph_policy_version!r} != {expected_graph_policy_version!r}"
        )

    day = data["day"]
    if type(day) is not int or day < 1:
        raise PhaseGraphError("day must be a positive integer")

    completed = data["completed_step_count"]
    if type(completed) is not int or completed < 0:
        raise PhaseGraphError("completed_step_count must be a non-negative integer")

    status = data["status"]
    if status not in {s.value for s in CursorStatus}:
        raise PhaseGraphError(f"invalid cursor status: {status!r}")

    next_node = data["next_node"]
    if not isinstance(next_node, str) or next_node not in _EXECUTABLE_NODES:
        raise PhaseGraphError(f"invalid next_node: {next_node!r}")

    pre = data["pre_cursor_resolved"]
    if not isinstance(pre, Sequence) or isinstance(pre, (str, bytes)):
        raise PhaseGraphError("pre_cursor_resolved must be an array")
    pre_tuple = tuple(pre)
    if pre_tuple != PRE_CURSOR_RESOLVED:
        raise PhaseGraphError("pre_cursor_resolved boundaries are incorrect")
    for item in pre_tuple:
        if not isinstance(item, str):
            raise PhaseGraphError("pre_cursor_resolved entries must be strings")

    if not is_cursor_graph_reachable(
        day=day,
        next_node=next_node,
        completed_step_count=completed,
        status=status,
    ):
        raise PhaseGraphError(
            "cursor violates graph reachability invariant: "
            f"day={day}, next_node={next_node!r}, "
            f"completed_step_count={completed}, status={status!r}"
        )

    cursor = PhaseCursor(
        schema_version=schema_version,
        ruleset_id=ruleset_id,
        ruleset_version=ruleset_version,
        graph_policy_id=graph_policy_id,
        graph_policy_version=graph_policy_version,
        day=day,
        next_node=next_node,
        completed_step_count=completed,
        status=status,
        pre_cursor_resolved=pre_tuple,
    )
    if max_days is not None:
        assert_cursor_allowed_for_max_days(cursor, max_days)
    return cursor


def cursor_from_mapping(
    data: object,
    *,
    max_days: Optional[int] = None,
    expected_ruleset_id: str = UK_S3_RULESET_ID,
    expected_ruleset_version: str = UK_S3_RULESET_VERSION,
) -> PhaseCursor:
    """Strict restore bound to the expected (game-selected) ruleset identity."""
    return validate_cursor(
        data,
        max_days=max_days,
        expected_ruleset_id=expected_ruleset_id,
        expected_ruleset_version=expected_ruleset_version,
    )


def _revalidate(cursor: PhaseCursor, *, max_days: Optional[int] = None) -> PhaseCursor:
    """Re-validate an in-process cursor against its own bound ruleset identity.

    The ruleset binding itself is enforced at restore time against the
    game-selected ruleset (``cursor_from_mapping``); graph policy identity stays
    pinned to the only supported lifecycle graph.
    """
    return validate_cursor(
        cursor.to_dict(),
        max_days=max_days,
        expected_ruleset_id=cursor.ruleset_id,
        expected_ruleset_version=cursor.ruleset_version,
    )


def mark_failed(cursor: PhaseCursor) -> PhaseCursor:
    """Record failure without advancing off the failing node."""
    _revalidate(cursor)
    if cursor.status != CursorStatus.READY.value:
        raise PhaseGraphError("only a ready cursor can be marked failed")
    return PhaseCursor(
        schema_version=cursor.schema_version,
        ruleset_id=cursor.ruleset_id,
        ruleset_version=cursor.ruleset_version,
        graph_policy_id=cursor.graph_policy_id,
        graph_policy_version=cursor.graph_policy_version,
        day=cursor.day,
        next_node=cursor.next_node,
        completed_step_count=cursor.completed_step_count,
        status=CursorStatus.FAILED.value,
        pre_cursor_resolved=cursor.pre_cursor_resolved,
    )


def advance_cursor(
    cursor: PhaseCursor,
    *,
    completed_node: str,
    has_winner: bool = False,
    no_murder_final_active: bool = False,
    max_days: int,
) -> PhaseCursor:
    """Advance only after a successful phase at cursor.next_node.

    has_winner / no_murder_final_active are authoritative engine facts at the
    boundary — not guessed by the graph.
    """
    _revalidate(cursor, max_days=max_days)
    if cursor.status != CursorStatus.READY.value:
        raise PhaseGraphError(f"cannot advance cursor in status {cursor.status!r}")
    if type(max_days) is not int or max_days < 1:
        raise PhaseGraphError("max_days must be a positive integer")
    if completed_node != cursor.next_node:
        raise PhaseGraphError(
            f"completed node {completed_node!r} does not match next_node "
            f"{cursor.next_node!r}"
        )
    if completed_node not in _EXECUTABLE_NODES:
        raise PhaseGraphError(f"unknown completed node: {completed_node!r}")

    day = cursor.day
    steps = cursor.completed_step_count + 1
    node = completed_node

    def _ready(next_node: str, *, day_value: int = day) -> PhaseCursor:
        out = PhaseCursor(
            schema_version=cursor.schema_version,
            ruleset_id=cursor.ruleset_id,
            ruleset_version=cursor.ruleset_version,
            graph_policy_id=cursor.graph_policy_id,
            graph_policy_version=cursor.graph_policy_version,
            day=day_value,
            next_node=next_node,
            completed_step_count=steps,
            status=CursorStatus.READY.value,
            pre_cursor_resolved=cursor.pre_cursor_resolved,
        )
        _revalidate(out)
        return out

    def _terminal(status: str, next_node: str) -> PhaseCursor:
        out = PhaseCursor(
            schema_version=cursor.schema_version,
            ruleset_id=cursor.ruleset_id,
            ruleset_version=cursor.ruleset_version,
            graph_policy_id=cursor.graph_policy_id,
            graph_policy_version=cursor.graph_policy_version,
            day=day,
            next_node=next_node,
            completed_step_count=steps,
            status=status,
            pre_cursor_resolved=cursor.pre_cursor_resolved,
        )
        _revalidate(out)
        return out

    if node == PhaseNode.DAY_START.value:
        if day == 1:
            return _ready(PhaseNode.OPENING_MISSION.value)
        return _ready(PhaseNode.BREAKFAST.value)

    if node == PhaseNode.OPENING_MISSION.value:
        # Opening day has no breakfast/social/round table. If the authoritative
        # no-murder final transition is already active, skip Turret.
        if no_murder_final_active:
            return _ready(PhaseNode.FINAL_FIREPIT.value)
        return _ready(PhaseNode.TURRET.value)

    if node == PhaseNode.BREAKFAST.value:
        return _ready(PhaseNode.MISSION.value)

    if node == PhaseNode.MISSION.value:
        return _ready(PhaseNode.PUBLIC_SOCIAL_DELIBERATION.value)

    if node == PhaseNode.PUBLIC_SOCIAL_DELIBERATION.value:
        return _ready(PhaseNode.ROUND_TABLE.value)

    if node == PhaseNode.ROUND_TABLE.value:
        if no_murder_final_active:
            return _ready(PhaseNode.FINAL_FIREPIT.value)
        return _ready(PhaseNode.TURRET.value)

    if node == PhaseNode.TURRET.value:
        next_day = day + 1
        if next_day > max_days:
            return _ready(PhaseNode.MAX_DAYS_UNRESOLVED.value, day_value=day)
        return _ready(PhaseNode.DAY_START.value, day_value=next_day)

    if node == PhaseNode.FINAL_FIREPIT.value:
        # Firepit is a winner boundary; finalization is GAME_END.
        return _ready(PhaseNode.GAME_END.value)

    if node == PhaseNode.GAME_END.value:
        # Cursor becomes COMPLETED only after GAME_END succeeds.
        return _terminal(CursorStatus.COMPLETED.value, PhaseNode.GAME_END.value)

    if node == PhaseNode.MAX_DAYS_UNRESOLVED.value:
        return _terminal(
            CursorStatus.UNRESOLVED.value, PhaseNode.MAX_DAYS_UNRESOLVED.value
        )

    raise PhaseGraphError(f"no transition defined for {node!r}")


def validate_phase_graph_policy(section: object) -> None:
    """Fail-closed ruleset section validation for the UK S3 graph policy."""
    if not isinstance(section, Mapping):
        raise PhaseGraphError("phase_graph must be an object")
    required = {
        "policy_id",
        "policy_version",
        "pre_cursor_resolved",
        "opening_executable",
        "normal_executable",
    }
    keys = set(section.keys())
    unknown = keys - required
    if unknown:
        raise PhaseGraphError(f"phase_graph unknown fields: {sorted(unknown)}")
    missing = required - keys
    if missing:
        raise PhaseGraphError(f"phase_graph missing fields: {sorted(missing)}")

    if section.get("policy_id") != UK_S3_GRAPH_POLICY_ID:
        raise PhaseGraphError(
            f"phase_graph policy_id must be {UK_S3_GRAPH_POLICY_ID!r}"
        )
    if section.get("policy_version") != UK_S3_GRAPH_POLICY_VERSION:
        raise PhaseGraphError(
            f"phase_graph policy_version must be {UK_S3_GRAPH_POLICY_VERSION!r}"
        )

    pre = section.get("pre_cursor_resolved")
    if not isinstance(pre, Sequence) or isinstance(pre, (str, bytes)):
        raise PhaseGraphError("phase_graph pre_cursor_resolved must be an array")
    if tuple(pre) != PRE_CURSOR_RESOLVED:
        raise PhaseGraphError("phase_graph pre_cursor_resolved mismatch")

    opening = section.get("opening_executable")
    if not isinstance(opening, Sequence) or isinstance(opening, (str, bytes)):
        raise PhaseGraphError("phase_graph opening_executable must be an array")
    if tuple(opening) != OPENING_EXECUTABLE:
        raise PhaseGraphError("phase_graph opening_executable mismatch")

    normal = section.get("normal_executable")
    if not isinstance(normal, Sequence) or isinstance(normal, (str, bytes)):
        raise PhaseGraphError("phase_graph normal_executable must be an array")
    if tuple(normal) != NORMAL_EXECUTABLE:
        raise PhaseGraphError("phase_graph normal_executable mismatch")


def graph_identity_from_ruleset(ruleset: Mapping[str, Any]) -> dict[str, str]:
    """Extract ruleset + graph policy identity for cursor binding."""
    identity = ruleset.get("identity")
    if not isinstance(identity, Mapping):
        raise PhaseGraphError("ruleset identity missing")
    phase_graph = ruleset.get("phase_graph")
    validate_phase_graph_policy(phase_graph)
    assert isinstance(phase_graph, Mapping)
    return {
        "ruleset_id": str(identity.get("id")),
        "ruleset_version": str(identity.get("version")),
        "graph_policy_id": str(phase_graph.get("policy_id")),
        "graph_policy_version": str(phase_graph.get("policy_version")),
    }


def initial_cursor_from_ruleset(ruleset: Mapping[str, Any]) -> PhaseCursor:
    identity = graph_identity_from_ruleset(ruleset)
    return initial_cursor(
        ruleset_id=identity["ruleset_id"],
        ruleset_version=identity["ruleset_version"],
        graph_policy_id=identity["graph_policy_id"],
        graph_policy_version=identity["graph_policy_version"],
    )

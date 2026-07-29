"""Pure UK S3 phase-graph cursor tests (L1 lifecycle)."""

from __future__ import annotations

import copy

import pytest

from src.traitorsim.core.phase_graph import (
    CURSOR_SCHEMA_VERSION,
    NORMAL_EXECUTABLE,
    OPENING_EXECUTABLE,
    PRE_CURSOR_RESOLVED,
    UK_S3_GRAPH_POLICY_ID,
    UK_S3_GRAPH_POLICY_VERSION,
    CursorStatus,
    PhaseCursor,
    PhaseGraphError,
    PhaseNode,
    advance_cursor,
    expected_normal_sequence,
    expected_opening_sequence,
    initial_cursor,
    mark_failed,
    validate_cursor,
    validate_phase_graph_policy,
)


def test_phase_graph_module_is_present() -> None:
    from src.traitorsim.core import phase_graph as pg

    assert pg.CURSOR_SCHEMA_VERSION == 1
    assert pg.UK_S3_GRAPH_POLICY_ID == "uk_s3_lifecycle"
    assert pg.UK_S3_GRAPH_POLICY_VERSION == "1.0.0"


def test_exact_opening_sequence() -> None:
    assert expected_opening_sequence() == (
        "DAY_START",
        "OPENING_MISSION",
        "TURRET",
    )
    assert OPENING_EXECUTABLE == expected_opening_sequence()
    assert "BREAKFAST" not in OPENING_EXECUTABLE
    assert "PUBLIC_SOCIAL_DELIBERATION" not in OPENING_EXECUTABLE
    assert "ROUND_TABLE" not in OPENING_EXECUTABLE

    cursor = initial_cursor()
    assert cursor.day == 1
    assert cursor.next_node == PhaseNode.DAY_START.value
    assert cursor.pre_cursor_resolved == PRE_CURSOR_RESOLVED

    path = []
    max_days = 10
    for _ in range(10):
        if cursor.next_node == PhaseNode.DAY_START.value and cursor.day != 1:
            break
        path.append(cursor.next_node)
        cursor = advance_cursor(
            cursor, completed_node=cursor.next_node, max_days=max_days
        )
        if cursor.day == 2 and cursor.next_node == PhaseNode.DAY_START.value:
            break

    assert path == list(OPENING_EXECUTABLE)
    assert cursor.day == 2
    assert cursor.next_node == PhaseNode.DAY_START.value


def test_exact_normal_day_sequence() -> None:
    assert expected_normal_sequence() == (
        "DAY_START",
        "BREAKFAST",
        "MISSION",
        "PUBLIC_SOCIAL_DELIBERATION",
        "ROUND_TABLE",
        "TURRET",
    )
    cursor = initial_cursor()
    # Finish day 1 opening
    for node in OPENING_EXECUTABLE:
        cursor = advance_cursor(cursor, completed_node=node, max_days=10)
    assert cursor.day == 2
    assert cursor.next_node == PhaseNode.DAY_START.value

    path = []
    for _ in range(10):
        path.append(cursor.next_node)
        cursor = advance_cursor(
            cursor, completed_node=cursor.next_node, max_days=10
        )
        if cursor.next_node == PhaseNode.DAY_START.value and cursor.day == 3:
            break

    assert path == list(NORMAL_EXECUTABLE)
    assert cursor.day == 3


def test_finale_edge_after_round_table_skips_turret() -> None:
    cursor = initial_cursor()
    for node in OPENING_EXECUTABLE:
        cursor = advance_cursor(cursor, completed_node=node, max_days=10)
    for node in (
        PhaseNode.DAY_START.value,
        PhaseNode.BREAKFAST.value,
        PhaseNode.MISSION.value,
        PhaseNode.PUBLIC_SOCIAL_DELIBERATION.value,
        PhaseNode.ROUND_TABLE.value,
    ):
        cursor = advance_cursor(
            cursor,
            completed_node=node,
            max_days=10,
            no_murder_final_active=(node == PhaseNode.ROUND_TABLE.value),
        )
    assert cursor.next_node == PhaseNode.FINAL_FIREPIT.value
    cursor = advance_cursor(
        cursor,
        completed_node=PhaseNode.FINAL_FIREPIT.value,
        has_winner=True,
        max_days=10,
    )
    assert cursor.status == CursorStatus.READY.value
    assert cursor.next_node == PhaseNode.GAME_END.value
    cursor = advance_cursor(
        cursor,
        completed_node=PhaseNode.GAME_END.value,
        max_days=10,
    )
    assert cursor.status == CursorStatus.COMPLETED.value
    assert cursor.next_node == PhaseNode.GAME_END.value


def test_opening_mission_skips_turret_when_no_murder_already_active() -> None:
    cursor = initial_cursor()
    cursor = advance_cursor(
        cursor, completed_node=PhaseNode.DAY_START.value, max_days=1
    )
    cursor = advance_cursor(
        cursor,
        completed_node=PhaseNode.OPENING_MISSION.value,
        no_murder_final_active=True,
        max_days=1,
    )
    assert cursor.next_node == PhaseNode.FINAL_FIREPIT.value


def test_breakfast_round_table_turret_ignore_has_winner_flag() -> None:
    """Early-day has_winner is non-canon; only FINAL_FIREPIT leads to GAME_END."""
    cursor = initial_cursor()
    for node in OPENING_EXECUTABLE:
        cursor = advance_cursor(cursor, completed_node=node, max_days=10)
    cursor = advance_cursor(
        cursor, completed_node=PhaseNode.DAY_START.value, max_days=10
    )
    after_breakfast = advance_cursor(
        cursor,
        completed_node=PhaseNode.BREAKFAST.value,
        has_winner=True,
        max_days=10,
    )
    assert after_breakfast.status == CursorStatus.READY.value
    assert after_breakfast.next_node == PhaseNode.MISSION.value

    cursor = after_breakfast
    for node in (
        PhaseNode.MISSION.value,
        PhaseNode.PUBLIC_SOCIAL_DELIBERATION.value,
    ):
        cursor = advance_cursor(cursor, completed_node=node, max_days=10)
    after_rt = advance_cursor(
        cursor,
        completed_node=PhaseNode.ROUND_TABLE.value,
        has_winner=True,
        max_days=10,
    )
    assert after_rt.next_node == PhaseNode.TURRET.value

    after_turret = advance_cursor(
        after_rt,
        completed_node=PhaseNode.TURRET.value,
        has_winner=True,
        max_days=10,
    )
    assert after_turret.status == CursorStatus.READY.value
    assert after_turret.next_node == PhaseNode.DAY_START.value
    assert after_turret.day == 3


def test_max_days_unresolved_once() -> None:
    cursor = initial_cursor()
    # Day 1 full opening with max_days=1
    for node in OPENING_EXECUTABLE:
        cursor = advance_cursor(cursor, completed_node=node, max_days=1)
    assert cursor.next_node == PhaseNode.MAX_DAYS_UNRESOLVED.value
    assert cursor.day == 1
    assert cursor.status == CursorStatus.READY.value
    cursor = advance_cursor(
        cursor, completed_node=PhaseNode.MAX_DAYS_UNRESOLVED.value, max_days=1
    )
    assert cursor.status == CursorStatus.UNRESOLVED.value
    with pytest.raises(PhaseGraphError):
        advance_cursor(
            cursor, completed_node=PhaseNode.MAX_DAYS_UNRESOLVED.value, max_days=1
        )


def test_failure_leaves_cursor_on_failing_node() -> None:
    cursor = initial_cursor()
    cursor = advance_cursor(
        cursor, completed_node=PhaseNode.DAY_START.value, max_days=5
    )
    assert cursor.next_node == PhaseNode.OPENING_MISSION.value
    failed = mark_failed(cursor)
    assert failed.status == CursorStatus.FAILED.value
    assert failed.next_node == PhaseNode.OPENING_MISSION.value
    assert failed.completed_step_count == cursor.completed_step_count
    with pytest.raises(PhaseGraphError):
        advance_cursor(
            failed, completed_node=PhaseNode.OPENING_MISSION.value, max_days=5
        )


def test_rejects_backwards_or_skipped_transition() -> None:
    cursor = initial_cursor()
    with pytest.raises(PhaseGraphError, match="does not match"):
        advance_cursor(
            cursor, completed_node=PhaseNode.TURRET.value, max_days=5
        )
    cursor = advance_cursor(
        cursor, completed_node=PhaseNode.DAY_START.value, max_days=5
    )
    with pytest.raises(PhaseGraphError, match="does not match"):
        advance_cursor(
            cursor, completed_node=PhaseNode.DAY_START.value, max_days=5
        )


def test_cursor_round_trip_and_malformed_rejection() -> None:
    cursor = initial_cursor()
    payload = cursor.to_dict()
    restored = validate_cursor(payload)
    assert restored == cursor

    bad = copy.deepcopy(payload)
    bad["extra"] = True
    with pytest.raises(PhaseGraphError, match="unknown"):
        validate_cursor(bad)

    bad = copy.deepcopy(payload)
    bad["schema_version"] = 2
    with pytest.raises(PhaseGraphError, match="schema_version"):
        validate_cursor(bad)

    bad = copy.deepcopy(payload)
    bad["day"] = 0
    with pytest.raises(PhaseGraphError, match="day"):
        validate_cursor(bad)

    bad = copy.deepcopy(payload)
    bad["next_node"] = "BREAKFAST_BUFFET"
    with pytest.raises(PhaseGraphError, match="next_node"):
        validate_cursor(bad)

    bad = copy.deepcopy(payload)
    bad["status"] = "paused"
    with pytest.raises(PhaseGraphError, match="status"):
        validate_cursor(bad)

    bad = copy.deepcopy(payload)
    bad["ruleset_id"] = "uk_s99"
    with pytest.raises(PhaseGraphError, match="ruleset mismatch"):
        validate_cursor(bad)

    bad = copy.deepcopy(payload)
    bad["graph_policy_id"] = "other"
    with pytest.raises(PhaseGraphError, match="graph policy mismatch"):
        validate_cursor(bad)

    bad = copy.deepcopy(payload)
    del bad["completed_step_count"]
    with pytest.raises(PhaseGraphError, match="missing"):
        validate_cursor(bad)


def test_phase_graph_policy_validation() -> None:
    section = {
        "policy_id": UK_S3_GRAPH_POLICY_ID,
        "policy_version": UK_S3_GRAPH_POLICY_VERSION,
        "pre_cursor_resolved": list(PRE_CURSOR_RESOLVED),
        "opening_executable": list(OPENING_EXECUTABLE),
        "normal_executable": list(NORMAL_EXECUTABLE),
    }
    validate_phase_graph_policy(section)
    bad = copy.deepcopy(section)
    bad["opening_executable"] = ["DAY_START", "BREAKFAST"]
    with pytest.raises(PhaseGraphError):
        validate_phase_graph_policy(bad)


def _cursor_payload(**overrides: object) -> dict:
    payload = initial_cursor().to_dict()
    payload.update(overrides)
    return payload


def test_validate_cursor_rejects_impossible_combinations() -> None:
    """Reachability invariant: opening len 3, normal day len 6."""
    # day 3 + ROUND_TABLE + completed_step_count 0
    with pytest.raises(PhaseGraphError, match="reachable|impossible|invariant"):
        validate_cursor(
            _cursor_payload(
                day=3,
                next_node=PhaseNode.ROUND_TABLE.value,
                completed_step_count=0,
            )
        )

    # day 1 + BREAKFAST
    with pytest.raises(PhaseGraphError, match="reachable|impossible|invariant"):
        validate_cursor(
            _cursor_payload(
                day=1,
                next_node=PhaseNode.BREAKFAST.value,
                completed_step_count=1,
            )
        )

    # day 2 + OPENING_MISSION
    with pytest.raises(PhaseGraphError, match="reachable|impossible|invariant"):
        validate_cursor(
            _cursor_payload(
                day=2,
                next_node=PhaseNode.OPENING_MISSION.value,
                completed_step_count=1,
            )
        )

    # terminal status with unrelated next node/count
    with pytest.raises(PhaseGraphError, match="reachable|impossible|invariant|terminal"):
        validate_cursor(
            _cursor_payload(
                day=1,
                next_node=PhaseNode.DAY_START.value,
                completed_step_count=0,
                status=CursorStatus.COMPLETED.value,
            )
        )


def test_validate_cursor_accepts_graph_reachable_ready_and_terminal() -> None:
    # day2 ROUND_TABLE READY: opening 3 + DAY_START + B + M + S = 7 steps before RT
    # At RT ready, completed_step_count = 3 + 0*6 + 4 = 7
    ok = validate_cursor(
        _cursor_payload(
            day=2,
            next_node=PhaseNode.ROUND_TABLE.value,
            completed_step_count=7,
        )
    )
    assert ok.next_node == PhaseNode.ROUND_TABLE.value

    # GAME_END READY only after FINAL_FIREPIT on day 2: RT complete -> FF ready
    # at base+5 (=8), FF complete -> GAME_END ready at base+6 (=9)
    ge = validate_cursor(
        _cursor_payload(
            day=2,
            next_node=PhaseNode.GAME_END.value,
            completed_step_count=9,
            status=CursorStatus.READY.value,
        )
    )
    assert ge.next_node == PhaseNode.GAME_END.value

    # COMPLETED only after GAME_END (ready steps + 1)
    done = validate_cursor(
        _cursor_payload(
            day=2,
            next_node=PhaseNode.GAME_END.value,
            completed_step_count=10,
            status=CursorStatus.COMPLETED.value,
        )
    )
    assert done.status == CursorStatus.COMPLETED.value

    # Day-1 GAME_END READY after FINAL_FIREPIT (opening no-murder path)
    ge_d1 = validate_cursor(
        _cursor_payload(
            day=1,
            next_node=PhaseNode.GAME_END.value,
            completed_step_count=3,
            status=CursorStatus.READY.value,
        )
    )
    assert ge_d1.next_node == PhaseNode.GAME_END.value

    # MAX_DAYS_UNRESOLVED READY at day1 (max_days=1 boundary)
    md = validate_cursor(
        _cursor_payload(
            day=1,
            next_node=PhaseNode.MAX_DAYS_UNRESOLVED.value,
            completed_step_count=3,
            status=CursorStatus.READY.value,
        )
    )
    assert md.next_node == PhaseNode.MAX_DAYS_UNRESOLVED.value

    unresolved = validate_cursor(
        _cursor_payload(
            day=1,
            next_node=PhaseNode.MAX_DAYS_UNRESOLVED.value,
            completed_step_count=4,
            status=CursorStatus.UNRESOLVED.value,
        )
    )
    assert unresolved.status == CursorStatus.UNRESOLVED.value


def test_validate_cursor_rejects_forged_early_win_game_end_cursors() -> None:
    """Historical READY GAME_END after breakfast/RT/turret is unreachable."""
    # day2 after breakfast would be steps=5; that is not a GAME_END boundary
    with pytest.raises(PhaseGraphError, match="reachable|impossible|invariant"):
        validate_cursor(
            _cursor_payload(
                day=2,
                next_node=PhaseNode.GAME_END.value,
                completed_step_count=5,
                status=CursorStatus.READY.value,
            )
        )
    # day2 after round table without firepit: steps=8 is FINAL_FIREPIT ready, not GAME_END
    with pytest.raises(PhaseGraphError, match="reachable|impossible|invariant"):
        validate_cursor(
            _cursor_payload(
                day=2,
                next_node=PhaseNode.GAME_END.value,
                completed_step_count=8,
                status=CursorStatus.READY.value,
            )
        )
    # day2 after turret: steps=9 is day3 DAY_START ready structurally as 3+6=9.
    # GAME_END at base+6 after turret-only path is no longer valid when it wasn't via FF.
    # base+6 (=9) IS valid for GAME_END after FINAL_FIREPIT — so use day2 completed=2
    # which was the old "breakfast win" adjacent nonsense at wrong day scale.
    with pytest.raises(PhaseGraphError, match="reachable|impossible|invariant"):
        validate_cursor(
            _cursor_payload(
                day=3,
                next_node=PhaseNode.GAME_END.value,
                completed_step_count=5,
                status=CursorStatus.READY.value,
            )
        )


def test_advance_winner_paths_go_through_final_firepit_then_game_end() -> None:
    cursor = initial_cursor()
    for node in OPENING_EXECUTABLE:
        cursor = advance_cursor(cursor, completed_node=node, max_days=10)
    for node in (
        PhaseNode.DAY_START.value,
        PhaseNode.BREAKFAST.value,
        PhaseNode.MISSION.value,
        PhaseNode.PUBLIC_SOCIAL_DELIBERATION.value,
        PhaseNode.ROUND_TABLE.value,
    ):
        cursor = advance_cursor(
            cursor,
            completed_node=node,
            max_days=10,
            no_murder_final_active=(node == PhaseNode.ROUND_TABLE.value),
        )
    assert cursor.next_node == PhaseNode.FINAL_FIREPIT.value
    cursor = advance_cursor(
        cursor,
        completed_node=PhaseNode.FINAL_FIREPIT.value,
        has_winner=True,
        max_days=10,
    )
    assert cursor.status == CursorStatus.READY.value
    assert cursor.next_node == PhaseNode.GAME_END.value
    finished = advance_cursor(
        cursor, completed_node=PhaseNode.GAME_END.value, max_days=10
    )
    assert finished.status == CursorStatus.COMPLETED.value
    assert finished.next_node == PhaseNode.GAME_END.value

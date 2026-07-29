"""Engine integration for the UK S3 phase-graph lifecycle cursor."""

from __future__ import annotations

import copy
from typing import Any, List

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix
from src.traitorsim.core.phase_graph import (
    CursorStatus,
    PhaseGraphError,
    PhaseNode,
    initial_cursor,
    validate_cursor,
)
from src.traitorsim.core.rulesets import load_ruleset
from src.traitorsim.events import EventType


class QuietGM:
    async def announce_game_start_async(self, *args, **kwargs):
        return "start"

    async def announce_finale_async(self, *args, **kwargs):
        return "finale"


class RecordingAgent:
    def __init__(self, player):
        self.player = player
        self.tool_context = {}


def make_state(count: int = 4) -> GameState:
    roles = [Role.TRAITOR] + [Role.FAITHFUL] * (count - 1)
    state = GameState(day=1)
    state.players = [
        Player(id=f"p{i}", name=f"P{i}", role=roles[i], alive=True)
        for i in range(count)
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    return state


def make_engine(state: GameState | None = None, *, max_days: int = 10) -> GameEngineAsync:
    engine = GameEngineAsync(
        GameConfig(
            total_players=4,
            num_traitors=1,
            max_days=max_days,
            enable_event_log=True,
            voice_mode="disabled",
        )
    )
    engine.game_state = state or make_state()
    engine.gm = QuietGM()
    engine.player_agents = {
        p.id: RecordingAgent(p) for p in engine.game_state.players if p.alive
    }
    return engine


def _install_phase_recorders(engine: GameEngineAsync, monkeypatch, calls: List[str]):
    async def day_start(day):
        calls.append(f"DAY_START:{day}")
        engine.game_state.day = day
        engine._emit_event(EventType.DAY_STARTED, {"day": day})

    async def breakfast():
        calls.append("BREAKFAST")

    async def mission():
        calls.append("MISSION")

    async def social():
        calls.append("PUBLIC_SOCIAL_DELIBERATION")

    async def round_table():
        calls.append("ROUND_TABLE")

    async def turret():
        calls.append("TURRET")

    async def firepit():
        calls.append("FINAL_FIREPIT")
        # Leave one traitor alive so role winner is traitors.
        for player in engine.game_state.players:
            if player.role == Role.FAITHFUL:
                player.alive = False
                break
        return Role.TRAITOR

    async def unresolved():
        calls.append("MAX_DAYS_UNRESOLVED")
        await GameEngineAsync._run_max_days_unresolved_async(engine)

    async def game_end():
        calls.append("GAME_END")
        await GameEngineAsync._run_game_end_async(engine)

    monkeypatch.setattr(engine, "_run_day_start_async", day_start)
    monkeypatch.setattr(engine, "_run_breakfast_phase_async", breakfast)
    monkeypatch.setattr(engine, "_run_mission_phase_async", mission)
    monkeypatch.setattr(engine, "_run_social_phase_async", social)
    monkeypatch.setattr(engine, "_run_roundtable_phase_async", round_table)
    monkeypatch.setattr(engine, "_run_turret_phase_async", turret)
    monkeypatch.setattr(engine, "_run_final_firepit_async", firepit)
    monkeypatch.setattr(engine, "_run_max_days_unresolved_async", unresolved)
    monkeypatch.setattr(engine, "_run_game_end_async", game_end)
    monkeypatch.setattr(engine, "_initialize_players", lambda: None)


@pytest.mark.asyncio
async def test_day1_opening_sequence_has_no_social_or_round_table(monkeypatch):
    engine = make_engine(max_days=2)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)

    result = await engine.run_lifecycle_steps_async(max_steps=3)
    assert result == "IN_PROGRESS"
    assert calls == ["DAY_START:1", "MISSION", "TURRET"]
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.day == 2
    assert cursor.next_node == PhaseNode.DAY_START.value
    assert "PUBLIC_SOCIAL_DELIBERATION" not in calls
    assert "ROUND_TABLE" not in calls
    assert "BREAKFAST" not in calls


@pytest.mark.asyncio
async def test_normal_day2_sequence(monkeypatch):
    engine = make_engine(max_days=3)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)

    # Day 1 opening (3 nodes) + day 2 full normal (6 nodes)
    result = await engine.run_lifecycle_steps_async(max_steps=9)
    assert result == "IN_PROGRESS"
    assert calls[:3] == ["DAY_START:1", "MISSION", "TURRET"]
    assert calls[3:9] == [
        "DAY_START:2",
        "BREAKFAST",
        "MISSION",
        "PUBLIC_SOCIAL_DELIBERATION",
        "ROUND_TABLE",
        "TURRET",
    ]
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.day == 3
    assert cursor.next_node == PhaseNode.DAY_START.value


@pytest.mark.asyncio
async def test_stop_resume_at_round_table_without_duplicate_phases(monkeypatch):
    engine = make_engine(max_days=5)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)

    # Opening 3 + day2 through PUBLIC_SOCIAL = DAY_START, BREAKFAST, MISSION, SOCIAL (4) => 7
    # next should be ROUND_TABLE
    first = await engine.run_lifecycle_steps_async(max_steps=7)
    assert first == "IN_PROGRESS"
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.next_node == PhaseNode.ROUND_TABLE.value
    assert calls.count("ROUND_TABLE") == 0
    assert calls.count("DAY_START:1") == 1

    checkpoint = copy.deepcopy(engine.game_state.phase_cursor)
    export = engine.game_state.to_export_dict()
    assert export["phase_cursor"] == checkpoint

    # Resume one step: execute ROUND_TABLE only
    second = await engine.run_lifecycle_steps_async(max_steps=1)
    assert second == "IN_PROGRESS"
    assert calls.count("ROUND_TABLE") == 1
    assert calls.count("MISSION") == 2  # day1 opening + day2
    assert calls.count("DAY_START:1") == 1
    assert calls.count("DAY_START:2") == 1
    cursor2 = validate_cursor(engine.game_state.phase_cursor)
    assert cursor2.next_node == PhaseNode.TURRET.value
    assert cursor2.completed_step_count == cursor.completed_step_count + 1

    # Resume again should not re-emit SESSION_STARTED via second bootstrap
    assert engine._lifecycle_bootstrapped is True


@pytest.mark.asyncio
async def test_stop_resume_immediately_after_round_table(monkeypatch):
    engine = make_engine(max_days=5)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)

    # 3 opening + DAY_START,BREAKFAST,MISSION,SOCIAL,ROUND_TABLE = 8
    await engine.run_lifecycle_steps_async(max_steps=8)
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.next_node == PhaseNode.TURRET.value
    assert calls.count("ROUND_TABLE") == 1

    restored = engine.game_state.restore_phase_cursor(copy.deepcopy(cursor.to_dict()))
    assert restored["next_node"] == PhaseNode.TURRET.value

    await engine.run_lifecycle_steps_async(max_steps=1)
    assert calls.count("TURRET") == 2  # day1 + day2
    assert calls.count("ROUND_TABLE") == 1


@pytest.mark.asyncio
async def test_failure_leaves_cursor_on_failing_node(monkeypatch):
    engine = make_engine(max_days=5)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)

    await engine.run_lifecycle_steps_async(max_steps=7)
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.next_node == PhaseNode.ROUND_TABLE.value

    async def boom():
        calls.append("ROUND_TABLE_FAIL")
        raise RuntimeError("ballot exploded")

    monkeypatch.setattr(engine, "_run_roundtable_phase_async", boom)
    with pytest.raises(RuntimeError, match="ballot exploded"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    failed = validate_cursor(engine.game_state.phase_cursor)
    assert failed.next_node == PhaseNode.ROUND_TABLE.value
    assert failed.status == CursorStatus.READY.value
    assert failed.completed_step_count == cursor.completed_step_count


@pytest.mark.asyncio
async def test_finale_after_round_table_skips_turret(monkeypatch):
    engine = make_engine(max_days=5)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)

    # Drive to day2 SOCIAL complete (7 steps), then enable no-murder before RT
    await engine.run_lifecycle_steps_async(max_steps=7)
    engine.game_state.activate_no_murder_final_transition(reason="test")
    assert validate_cursor(engine.game_state.phase_cursor).next_node == (
        PhaseNode.ROUND_TABLE.value
    )

    result = await engine.run_lifecycle_steps_async(max_steps=3)
    # ROUND_TABLE then FINAL_FIREPIT then GAME_END -> completed
    assert "FINAL_FIREPIT" in calls
    assert "GAME_END" in calls
    assert calls.count("TURRET") == 1  # only day-1 turret
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.status == CursorStatus.COMPLETED.value
    assert cursor.next_node == PhaseNode.GAME_END.value
    assert result == "TRAITOR"


@pytest.mark.asyncio
async def test_max_days_unresolved_once(monkeypatch):
    engine = make_engine(max_days=1)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)

    result = await engine.run_game_async()
    assert result == "UNRESOLVED"
    assert calls.count("MAX_DAYS_UNRESOLVED") == 1
    assert calls == ["DAY_START:1", "MISSION", "TURRET", "MAX_DAYS_UNRESOLVED"]
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.status == CursorStatus.UNRESOLVED.value

    # Running again must not re-fire unresolved side effects.
    calls.clear()
    again = await engine.run_lifecycle_steps_async(max_steps=5)
    assert again == "UNRESOLVED"
    assert calls == []


@pytest.mark.asyncio
async def test_malformed_cursor_rejected_on_restore():
    engine = make_engine()
    with pytest.raises(PhaseGraphError):
        engine.game_state.restore_phase_cursor({"schema_version": 1})

    good = initial_cursor().to_dict()
    engine.game_state.restore_phase_cursor(good)
    bad = copy.deepcopy(good)
    bad["ruleset_id"] = "other"
    with pytest.raises(PhaseGraphError, match="ruleset mismatch"):
        engine.game_state.restore_phase_cursor(bad)


@pytest.mark.asyncio
async def test_run_game_async_full_opening_then_unresolved_respects_graph(monkeypatch):
    engine = make_engine(max_days=1)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)
    assert await engine.run_game_async() == "UNRESOLVED"
    # No day-1 social/RT
    assert "PUBLIC_SOCIAL_DELIBERATION" not in calls
    assert "ROUND_TABLE" not in calls


def test_ruleset_exposes_versioned_phase_graph_policy():
    contract = load_ruleset("uk_s3")
    graph = contract["phase_graph"]
    assert graph["policy_id"] == "uk_s3_lifecycle"
    assert graph["policy_version"] == "1.0.0"
    assert graph["opening_executable"] == (
        "DAY_START",
        "OPENING_MISSION",
        "TURRET",
    )
    assert graph["normal_executable"][0] == "DAY_START"
    assert "BREAKFAST" in graph["normal_executable"]
    assert "BREAKFAST" not in graph["opening_executable"]


def test_export_dict_includes_cursor():
    state = make_state()
    state.restore_phase_cursor(initial_cursor().to_dict())
    exported = state.to_export_dict()
    assert exported["phase_cursor"]["next_node"] == "DAY_START"
    assert exported["phase_cursor"]["graph_policy_id"] == "uk_s3_lifecycle"


def test_export_phase_cursor_is_deep_independent_copy():
    state = make_state()
    state.restore_phase_cursor(initial_cursor().to_dict())
    exported = state.to_export_dict()
    assert exported["phase_cursor"] is not state.phase_cursor
    exported["phase_cursor"]["pre_cursor_resolved"].append("mutated")
    assert "mutated" not in state.phase_cursor["pre_cursor_resolved"]
    assert list(state.phase_cursor["pre_cursor_resolved"]) == [
        "opening_train_twist",
        "host_role_selection",
    ]


@pytest.mark.asyncio
async def test_fresh_engine_resume_does_not_rebootstrap(monkeypatch, tmp_path):
    """Populate authoritative state + bus history, install on a new engine."""

    class RecordingBus:
        def __init__(self):
            self.session_id = "resume-test"
            self.records: List[dict] = []

        def emit(self, event_type, day, phase, payload=None, **kwargs):
            self.records.append(
                {
                    "type": getattr(event_type, "value", event_type),
                    "day": day,
                    "phase": str(getattr(phase, "value", phase)),
                    "payload": dict(payload or {}),
                }
            )

        def write_snapshot(self, *a, **k):
            return None

        def write_host_snapshot(self, *a, **k):
            return None

    # Build a same-engine checkpoint at day2 ROUND_TABLE first.
    seed = make_engine(max_days=5)
    calls: List[str] = []
    _install_phase_recorders(seed, monkeypatch, calls)
    await seed.run_lifecycle_steps_async(max_steps=7)
    cursor = validate_cursor(seed.game_state.phase_cursor)
    assert cursor.next_node == PhaseNode.ROUND_TABLE.value
    assert cursor.day == 2

    # Authoritative populated state with non-initial cursor.
    state = make_state()
    state.day = cursor.day
    state.phase_cursor = copy.deepcopy(cursor.to_dict())

    bus = RecordingBus()
    bus.emit(
        EventType.SESSION_STARTED,
        day=1,
        phase="initialization",
        payload={"players": [], "total_players": 4, "num_traitors": 1, "rule_set": "uk"},
    )
    bus.emit(EventType.DAY_STARTED, day=1, phase="mission", payload={"day": 1})
    bus.emit(EventType.DAY_STARTED, day=2, phase="breakfast", payload={"day": 2})
    session_before = sum(
        1 for r in bus.records if r["type"] == EventType.SESSION_STARTED.value
    )
    day_before = sum(
        1 for r in bus.records if r["type"] == EventType.DAY_STARTED.value
    )
    assert session_before == 1
    assert day_before == 2

    fresh = GameEngineAsync(
        GameConfig(
            total_players=4,
            num_traitors=1,
            max_days=5,
            enable_event_log=True,
            voice_mode="disabled",
            seer_mission_day=2,
        ),
        event_bus=bus,
    )
    fresh.game_state = state
    fresh.gm = QuietGM()
    fresh.player_agents = {
        p.id: RecordingAgent(p) for p in fresh.game_state.players if p.alive
    }
    assert fresh._lifecycle_bootstrapped is False

    announce_calls = {"n": 0}
    init_calls = {"n": 0}
    seer_calls = {"n": 0}

    async def track_announce(*a, **k):
        announce_calls["n"] += 1
        return "start"

    def track_init():
        init_calls["n"] += 1

    def track_seer(**kwargs):
        seer_calls["n"] += 1

    monkeypatch.setattr(fresh.gm, "announce_game_start_async", track_announce)
    monkeypatch.setattr(fresh, "_initialize_players", track_init)
    monkeypatch.setattr(fresh, "schedule_seer_directive", track_seer)

    resume_calls: List[str] = []
    _install_phase_recorders(fresh, monkeypatch, resume_calls)
    # Re-bind announce tracker after recorder install (recorder does not touch gm start).
    monkeypatch.setattr(fresh.gm, "announce_game_start_async", track_announce)
    monkeypatch.setattr(fresh, "_initialize_players", track_init)

    result = await fresh.run_lifecycle_steps_async(max_steps=1)
    assert result == "IN_PROGRESS"
    assert announce_calls["n"] == 0
    assert init_calls["n"] == 0
    assert seer_calls["n"] == 0
    assert resume_calls == ["ROUND_TABLE"]
    assert resume_calls.count("DAY_START:1") == 0
    assert resume_calls.count("DAY_START:2") == 0

    session_after = sum(
        1 for r in bus.records if r["type"] == EventType.SESSION_STARTED.value
    )
    day_after = sum(
        1 for r in bus.records if r["type"] == EventType.DAY_STARTED.value
    )
    assert session_after == 1
    assert day_after == 2

    cursor2 = validate_cursor(fresh.game_state.phase_cursor)
    assert cursor2.next_node == PhaseNode.TURRET.value
    assert fresh._lifecycle_bootstrapped is True

    # Same-engine resume remains green (no second bootstrap side effects).
    await fresh.run_lifecycle_steps_async(max_steps=1)
    assert resume_calls.count("TURRET") == 1
    assert announce_calls["n"] == 0
    assert session_after == sum(
        1 for r in bus.records if r["type"] == EventType.SESSION_STARTED.value
    )


@pytest.mark.asyncio
async def test_fresh_game_still_bootstraps_once(monkeypatch):
    engine = make_engine(max_days=2)
    # Ensure empty roster + no cursor => full bootstrap path.
    engine.game_state = GameState(day=1)
    engine.player_agents = {}
    announce_calls = {"n": 0}

    async def track_announce(*a, **k):
        announce_calls["n"] += 1
        return "start"

    monkeypatch.setattr(engine.gm, "announce_game_start_async", track_announce)

    def fake_init():
        engine.game_state.players = make_state().players
        engine.game_state.trust_matrix = TrustMatrix(
            [p.id for p in engine.game_state.players]
        )
        engine.player_agents = {
            p.id: RecordingAgent(p) for p in engine.game_state.players
        }

    monkeypatch.setattr(engine, "_initialize_players", fake_init)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)
    monkeypatch.setattr(engine, "_initialize_players", fake_init)

    await engine.run_lifecycle_steps_async(max_steps=0)
    assert announce_calls["n"] == 1
    assert engine.game_state.phase_cursor is not None
    assert validate_cursor(engine.game_state.phase_cursor).next_node == (
        PhaseNode.DAY_START.value
    )
    # Second call must not re-announce.
    await engine.run_lifecycle_steps_async(max_steps=0)
    assert announce_calls["n"] == 1


def test_restore_rejects_impossible_and_max_days_overflow():
    state = make_state()
    with pytest.raises(PhaseGraphError):
        state.restore_phase_cursor(
            {
                **initial_cursor().to_dict(),
                "day": 3,
                "next_node": PhaseNode.ROUND_TABLE.value,
                "completed_step_count": 0,
            }
        )

    engine = make_engine(max_days=3)
    # day 5 READY DAY_START is structurally reachable only for max_days>=5
    # Engine with max_days=3 must reject day exceeding max_days.
    payload = initial_cursor().to_dict()
    # Fabricate steps as if opening+2 normal days to day 5 start: 3+3*6=21 — but
    # day 5 exceeds engine max_days=3.
    payload.update(
        {
            "day": 5,
            "next_node": PhaseNode.DAY_START.value,
            "completed_step_count": 3 + 3 * 6,
            "status": CursorStatus.READY.value,
        }
    )
    # Structural validate may accept; engine restore/bootstrap must reject.
    from src.traitorsim.core.phase_graph import validate_cursor as vc

    # If structural invariant requires some max_days, day5 start is OK structurally.
    try:
        vc(payload)
        structural_ok = True
    except PhaseGraphError:
        structural_ok = False

    if structural_ok:
        with pytest.raises(PhaseGraphError, match="max_days|exceed"):
            engine.game_state.restore_phase_cursor(
                payload, max_days=engine.config.max_days
            )
    else:
        with pytest.raises(PhaseGraphError):
            engine.game_state.restore_phase_cursor(
                payload, max_days=engine.config.max_days
            )

    # Exact MAX_DAYS_UNRESOLVED boundary for max_days=3 is allowed.
    boundary = initial_cursor().to_dict()
    # After day3 turret: steps = 3 + 2*6 = 15
    boundary.update(
        {
            "day": 3,
            "next_node": PhaseNode.MAX_DAYS_UNRESOLVED.value,
            "completed_step_count": 15,
            "status": CursorStatus.READY.value,
        }
    )
    engine.game_state.restore_phase_cursor(boundary, max_days=3)
    assert engine.game_state.phase_cursor["next_node"] == (
        PhaseNode.MAX_DAYS_UNRESOLVED.value
    )


@pytest.mark.asyncio
async def test_game_end_without_authoritative_winner_fails_closed() -> None:
    engine = make_engine(max_days=5)
    payload = initial_cursor().to_dict()
    payload.update(
        {
            "day": 1,
            "next_node": PhaseNode.GAME_END.value,
            "completed_step_count": 3,
            "status": CursorStatus.READY.value,
        }
    )
    engine.game_state.restore_phase_cursor(payload, max_days=5)

    with pytest.raises(PhaseGraphError, match="authoritative winner"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    cursor = validate_cursor(engine.game_state.phase_cursor, max_days=5)
    assert cursor.status == CursorStatus.READY.value
    assert cursor.next_node == PhaseNode.GAME_END.value
    assert cursor.completed_step_count == 3


@pytest.mark.asyncio
async def test_game_end_finalization_retries_without_rerunning_prior_phase(
    monkeypatch,
):
    engine = make_engine(max_days=5)
    calls: List[str] = []
    _install_phase_recorders(engine, monkeypatch, calls)

    # Drive to day2 breakfast ready: opening 3 + DAY_START = 4 steps, next BREAKFAST
    await engine.run_lifecycle_steps_async(max_steps=4)
    assert validate_cursor(engine.game_state.phase_cursor).next_node == (
        PhaseNode.BREAKFAST.value
    )

    async def breakfast_win():
        calls.append("BREAKFAST")
        # Authoritative role-wipe win as the real engine would record it.
        from src.traitorsim.core.game_state import FinaleStatus

        for player in engine.game_state.players:
            if player.role == Role.TRAITOR:
                player.alive = False
        engine.game_state.finale.status = FinaleStatus.ENDED
        engine.game_state.finale.winner = Role.FAITHFUL
        engine.game_state.finale.terminal_condition = "all_traitors_eliminated"
        engine.game_state.finale.unresolved_reason = None

    monkeypatch.setattr(engine, "_run_breakfast_phase_async", breakfast_win)

    finale_attempts = {"n": 0}

    async def flaky_finale(winner, survivors):
        finale_attempts["n"] += 1
        if finale_attempts["n"] == 1:
            raise RuntimeError("gm finale boom")
        return "finale-ok"

    monkeypatch.setattr(engine.gm, "announce_finale_async", flaky_finale)

    ended_payloads: List[dict] = []
    real_emit = engine._emit_event

    def tracking_emit(event_type, payload=None):
        if event_type == EventType.GAME_ENDED:
            ended_payloads.append(dict(payload or {}))
        return real_emit(event_type, payload)

    monkeypatch.setattr(engine, "_emit_event", tracking_emit)

    with pytest.raises(RuntimeError, match="gm finale boom"):
        await engine.run_lifecycle_steps_async(max_steps=2)

    mid = validate_cursor(engine.game_state.phase_cursor)
    assert mid.status == CursorStatus.READY.value
    assert mid.next_node == PhaseNode.GAME_END.value
    assert calls.count("BREAKFAST") == 1
    assert ended_payloads == []

    # Retry executes GAME_END again (first attempt raised inside the handler after
    # the recorder marked entry), not breakfast.
    result = await engine.run_lifecycle_steps_async(max_steps=1)
    assert result == "FAITHFUL"
    assert calls.count("BREAKFAST") == 1
    assert calls.count("GAME_END") == 2
    assert finale_attempts["n"] == 2
    assert len(ended_payloads) == 1
    assert ended_payloads[0]["winner"] == Role.FAITHFUL.value
    final = validate_cursor(engine.game_state.phase_cursor)
    assert final.status == CursorStatus.COMPLETED.value
    assert final.next_node == PhaseNode.GAME_END.value

    # Terminal resume must not emit a second GAME_ENDED.
    again = await engine.run_lifecycle_steps_async(max_steps=5)
    assert again == "FAITHFUL"
    assert len(ended_payloads) == 1
    assert calls.count("GAME_END") == 2

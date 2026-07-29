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
from src.traitorsim.events import EventBus, EventType


class QuietGM:
    async def announce_game_start_async(self, *args, **kwargs):
        return "start"

    async def announce_finale_async(self, *args, **kwargs):
        return "finale"

    async def announce_banishment_async(self, *args, **kwargs):
        return "banished"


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

    result = await engine.run_lifecycle_steps_async(max_steps=2)
    # Sequencing-only fixture mocks the firepit; stop before authoritative GAME_END.
    assert "FINAL_FIREPIT" in calls
    assert "GAME_END" not in calls
    assert calls.count("TURRET") == 1  # only day-1 turret
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.status == CursorStatus.READY.value
    assert cursor.next_node == PhaseNode.GAME_END.value
    assert result == "IN_PROGRESS"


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
    """GAME_END after real FINAL_FIREPIT; failed announcement retries only GAME_END."""
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    _install_unanimous_end_scripts(engine)

    firepit_calls = {"n": 0}
    real_firepit = engine._run_final_firepit_async

    async def tracking_firepit():
        firepit_calls["n"] += 1
        return await real_firepit()

    monkeypatch.setattr(engine, "_run_final_firepit_async", tracking_firepit)
    finale_attempts = {"n": 0}

    async def flaky_finale(winner, survivors):
        finale_attempts["n"] += 1
        if finale_attempts["n"] == 1:
            raise RuntimeError("gm finale boom")
        return "finale-ok"

    monkeypatch.setattr(engine.gm, "announce_finale_async", flaky_finale)

    ended_payloads: List[dict] = []
    real_once = engine._publish_event_once

    def tracking_once(event_type, payload=None):
        if event_type == EventType.GAME_ENDED:
            ended_payloads.append(dict(payload or {}))
        return real_once(event_type, payload)

    monkeypatch.setattr(engine, "_publish_event_once", tracking_once)

    # Real FINAL_FIREPIT succeeds; GAME_END fails inside announcement.
    with pytest.raises(RuntimeError, match="gm finale boom"):
        await engine.run_lifecycle_steps_async(max_steps=2)

    mid = validate_cursor(engine.game_state.phase_cursor)
    assert mid.status == CursorStatus.READY.value
    assert mid.next_node == PhaseNode.GAME_END.value
    assert firepit_calls["n"] == 1
    assert ended_payloads == []

    result = await engine.run_lifecycle_steps_async(max_steps=1)
    assert result == "TRAITOR"
    assert firepit_calls["n"] == 1
    assert finale_attempts["n"] == 2
    assert len(ended_payloads) == 1
    assert ended_payloads[0]["winner"] == Role.TRAITOR.value
    final = validate_cursor(engine.game_state.phase_cursor)
    assert final.status == CursorStatus.COMPLETED.value
    assert final.next_node == PhaseNode.GAME_END.value

    again = await engine.run_lifecycle_steps_async(max_steps=5)
    assert again == "TRAITOR"
    assert len(ended_payloads) == 1
    assert firepit_calls["n"] == 1


# ---------------------------------------------------------------------------
# Lifecycle-authority regressions (canon-v2 slice 06)
# ---------------------------------------------------------------------------


class FinaleScriptAgent:
    """Deterministic finale agent used by real _run_final_firepit_async."""

    def __init__(self, player, decisions=None, ballots=None):
        self.player = player
        self.decisions = list(decisions or [])
        self.ballots = list(ballots or [])
        self.tool_context = {}
        self.decision_calls = 0
        self.ballot_calls = 0

    async def decide_finale_end_banish_async(self, finale_round, allowed_options):
        self.decision_calls += 1
        return self.decisions.pop(0) if self.decisions else None

    async def cast_finale_banishment_vote_async(
        self, finale_round, subround, allowed_target_ids, public_rounds
    ):
        self.ballot_calls += 1
        return self.ballots.pop(0) if self.ballots else None


def _finale_ready_state(*, day: int = 2) -> GameState:
    from src.traitorsim.core.enums import GamePhase

    state = make_state(4)
    state.day = day
    state.phase = GamePhase.ROUNDTABLE
    state.activate_no_murder_final_transition(reason="test_final_entry")
    return state


def _cursor_at_final_firepit(*, day: int = 2) -> dict:
    payload = initial_cursor().to_dict()
    if day == 1:
        payload.update(
            {
                "day": 1,
                "next_node": PhaseNode.FINAL_FIREPIT.value,
                "completed_step_count": 2,
                "status": CursorStatus.READY.value,
            }
        )
    else:
        # day2: opening 3 + DAY_START+B+M+S+RT = 8 → FINAL_FIREPIT ready
        base = 3 + (day - 2) * 6
        payload.update(
            {
                "day": day,
                "next_node": PhaseNode.FINAL_FIREPIT.value,
                "completed_step_count": base + 5,
                "status": CursorStatus.READY.value,
            }
        )
    return payload


def _install_unanimous_end_scripts(engine: GameEngineAsync) -> dict:
    agents = {}
    for player in engine.game_state.alive_players:
        agent = FinaleScriptAgent(
            player,
            decisions=[{"decision": "end", "explanation": f"{player.name} ends."}],
        )
        agents[player.id] = agent
        engine.player_agents[player.id] = agent
    return agents


async def _real_ended_engine_at_game_end(*, max_days: int = 10) -> GameEngineAsync:
    state = _finale_ready_state()
    engine = make_engine(state, max_days=max_days)
    state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=max_days)
    _install_unanimous_end_scripts(engine)
    await engine.run_lifecycle_steps_async(max_steps=1)
    cursor = validate_cursor(state.phase_cursor)
    assert cursor.status == CursorStatus.READY.value
    assert cursor.next_node == PhaseNode.GAME_END.value
    return engine


def _install_banish_once_scripts(engine: GameEngineAsync, target_id: str = "p1") -> dict:
    """All banish; majority pile onto target_id so no runoff."""
    agents = {}
    alive = [p for p in engine.game_state.players if p.alive]
    for player in alive:
        ballots = []
        if player.id != target_id:
            ballots.append(
                {
                    "target_player_id": target_id,
                    "explanation": f"{player.name} banishes {target_id}.",
                }
            )
        else:
            # target votes someone else; still loses 3-1
            other = next(p.id for p in alive if p.id != target_id)
            ballots.append(
                {
                    "target_player_id": other,
                    "explanation": f"{player.name} votes {other}.",
                }
            )
        agent = FinaleScriptAgent(
            player,
            decisions=[
                {"decision": "banish", "explanation": f"{player.name} banishes."}
            ],
            ballots=ballots,
        )
        # After first banishment, remaining three end unanimously.
        if player.id != target_id:
            agent.decisions.append(
                {"decision": "end", "explanation": f"{player.name} ends later."}
            )
        agents[player.id] = agent
        engine.player_agents[player.id] = agent
    return agents


def _reconstruct_state_from_export(export: dict) -> GameState:
    from src.traitorsim.core.enums import GamePhase
    from src.traitorsim.core.game_state import FinaleState, NoMurderFinalTransition

    state = GameState(day=export["day"])
    state.phase = GamePhase(export["phase"]) if export.get("phase") else GamePhase.INIT
    state.prize_pot = export.get("prize_pot", 0.0)
    state.players = [
        Player(
            id=pdata["id"],
            name=pdata["name"],
            role=Role(pdata["role"]),
            alive=pdata["alive"],
        )
        for pdata in export["players"].values()
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    state.banished_players = list(export.get("banished_players") or [])
    state.events = copy.deepcopy(export.get("events") or [])
    state.finale = FinaleState.from_dict(export["finale"])
    nm = export.get("no_murder_final_transition") or {}
    state.no_murder_final_transition = NoMurderFinalTransition(
        active=bool(nm.get("active", False)),
        entry_day=nm.get("entry_day"),
        surviving_roster_ids=list(nm.get("surviving_roster_ids") or []),
        observed_roster_ids=list(nm.get("observed_roster_ids") or []),
        target_roster=int(nm.get("target_roster") or 4),
        target_match=nm.get("target_match"),
        transition_reason=nm.get("transition_reason"),
        winner=nm.get("winner"),
    )
    if export.get("phase_cursor") is not None:
        state.restore_phase_cursor(copy.deepcopy(export["phase_cursor"]))
    state.restore_lifecycle_authority(
        lifecycle_result=export.get("lifecycle_result"),
        game_end_announcement_completed=export.get(
            "game_end_announcement_completed", False
        ),
        game_ended_published=export.get("game_ended_published", False),
    )
    return state


@pytest.mark.asyncio
async def test_final_firepit_resume_after_committed_decision_same_engine(monkeypatch):
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    agents = _install_banish_once_scripts(engine, target_id="p1")

    boom = {"armed": True}
    real_collect = GameEngineAsync._collect_finale_ballot

    async def collect_once(self, round_number, subround, voter_ids, target_ids):
        record = await real_collect(self, round_number, subround, voter_ids, target_ids)
        if boom["armed"] and subround == "initial":
            boom["armed"] = False
            # Decision vector is already committed; fail before ballot publish.
            raise RuntimeError("ballot collection exploded")
        return record

    monkeypatch.setattr(GameEngineAsync, "_collect_finale_ballot", collect_once)

    with pytest.raises(RuntimeError, match="ballot collection exploded"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    assert engine.game_state.finale.status.value == "active"
    assert len(engine.game_state.finale.decision_rounds) == 1
    assert engine.game_state.finale.banishment_rounds == []
    decision_calls_after_fail = sum(a.decision_calls for a in agents.values())
    assert decision_calls_after_fail == 4

    # Re-arm agents for remaining ballot + later end round (scripts partially consumed).
    # Decision scripts were consumed; resume must NOT re-request decisions.
    for agent in agents.values():
        if not agent.ballots and agent.player.alive and agent.player.id != "p1":
            agent.ballots.append(
                {
                    "target_player_id": "p1",
                    "explanation": f"{agent.player.name} banishes p1.",
                }
            )
        if agent.player.id == "p1" and not agent.ballots:
            agent.ballots.append(
                {"target_player_id": "p0", "explanation": "P1 votes p0."}
            )

    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.status == CursorStatus.READY.value
    assert cursor.next_node == PhaseNode.FINAL_FIREPIT.value

    result = await engine.run_lifecycle_steps_async(max_steps=2)
    assert len(engine.game_state.finale.decision_rounds) == 2  # banish round + end round
    assert sum(a.decision_calls for a in agents.values()) == 4 + 3  # no recollect of r1
    assert result in {"TRAITOR", "FAITHFUL", "IN_PROGRESS"}
    # Completing firepit + game_end
    final = validate_cursor(engine.game_state.phase_cursor)
    assert final.status == CursorStatus.COMPLETED.value
    assert result in {"TRAITOR", "FAITHFUL"}


@pytest.mark.asyncio
async def test_final_firepit_fresh_engine_resume_after_ballot_publication(monkeypatch):
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    agents = _install_banish_once_scripts(engine, target_id="p1")

    boom = {"armed": True}
    real_terminate = GameEngineAsync._terminate_finale

    # Fail after first initial ballot is published, before banishment mutation.
    real_publish = GameEngineAsync._publish_finale_ballot

    def publish_and_maybe_boom(self, record):
        real_publish(self, record)
        if boom["armed"] and record.get("subround") == "initial":
            boom["armed"] = False
            raise RuntimeError("post-ballot crash")

    monkeypatch.setattr(GameEngineAsync, "_publish_finale_ballot", publish_and_maybe_boom)

    with pytest.raises(RuntimeError, match="post-ballot crash"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    assert len(engine.game_state.finale.decision_rounds) == 1
    assert len(engine.game_state.finale.banishment_rounds) == 1
    export = engine.game_state.to_export_dict()

    restored = _reconstruct_state_from_export(export)
    fresh = make_engine(restored, max_days=10)
    # Restore scripts for remaining living players after eventual banish + end.
    for player in fresh.game_state.players:
        if not player.alive:
            continue
        # Ballot already published — resume must not recollect decision or initial ballot.
        decisions = []
        ballots = []
        if player.id != "p1":
            decisions.append(
                {"decision": "end", "explanation": f"{player.name} ends later."}
            )
        agent = FinaleScriptAgent(player, decisions=decisions, ballots=ballots)
        fresh.player_agents[player.id] = agent

    decision_events_before = sum(
        1
        for e in fresh.game_state.events
        if e.get("type") == "FINALE_DECISION_ROUND_PUBLISHED"
    )
    ballot_events_before = sum(
        1
        for e in fresh.game_state.events
        if e.get("type") == "FINALE_BALLOT_ROUND_PUBLISHED"
    )

    result = await fresh.run_lifecycle_steps_async(max_steps=5)
    assert result in {"TRAITOR", "FAITHFUL"}
    decision_events_after = sum(
        1
        for e in fresh.game_state.events
        if e.get("type") == "FINALE_DECISION_ROUND_PUBLISHED"
    )
    ballot_events_after = sum(
        1
        for e in fresh.game_state.events
        if e.get("type") == "FINALE_BALLOT_ROUND_PUBLISHED"
    )
    # First decision + first ballot must not duplicate; a second decision (end) is ok.
    assert decision_events_before == 1
    assert ballot_events_before == 1
    assert decision_events_after == 2
    assert ballot_events_after == 1
    assert fresh.game_state.finale.banished_player_ids == ["p1"]
    final = validate_cursor(fresh.game_state.phase_cursor)
    assert final.status == CursorStatus.COMPLETED.value


@pytest.mark.asyncio
async def test_malformed_active_finale_resume_rejects_before_mutation():
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    # Force ACTIVE without consistent authority.
    from src.traitorsim.core.game_state import FinaleState, FinaleStatus

    engine.game_state.finale = FinaleState(
        status=FinaleStatus.ACTIVE,
        entry_day=engine.game_state.day,
        initial_roster_ids=["p0", "p1"],  # malformed vs living 4
        started_emitted=True,
        b6a_consumed=True,
    )
    engine.game_state.no_murder_final_transition.active = False
    before = copy.deepcopy(engine.game_state.to_export_dict()["finale"])
    alive_before = [p.alive for p in engine.game_state.players]

    with pytest.raises(ValueError, match="malformed|inconsistent|resume|ACTIVE"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    assert engine.game_state.to_export_dict()["finale"] == before
    assert [p.alive for p in engine.game_state.players] == alive_before
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.next_node == PhaseNode.FINAL_FIREPIT.value
    assert cursor.status == CursorStatus.READY.value


@pytest.mark.asyncio
async def test_game_end_post_publication_failure_exactly_once_and_fresh_restore(
    monkeypatch,
):
    engine = await _real_ended_engine_at_game_end(max_days=10)
    state = engine.game_state

    announce_n = {"n": 0}
    ended_n = {"n": 0}

    async def track_announce(winner, survivors):
        announce_n["n"] += 1
        return "finale"

    real_publish = engine._publish_event_once

    def tracking_publish(event_type, payload=None):
        if event_type == EventType.GAME_ENDED:
            ended_n["n"] += 1
        return real_publish(event_type, payload)

    monkeypatch.setattr(engine.gm, "announce_finale_async", track_announce)
    monkeypatch.setattr(engine, "_publish_event_once", tracking_publish)

    boom = {"armed": True}
    real_end = GameEngineAsync._run_game_end_async

    async def end_then_boom(self):
        await real_end(self)
        if boom["armed"]:
            boom["armed"] = False
            raise RuntimeError("post-publication boom")

    monkeypatch.setattr(GameEngineAsync, "_run_game_end_async", end_then_boom)

    with pytest.raises(RuntimeError, match="post-publication boom"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    mid = validate_cursor(engine.game_state.phase_cursor)
    assert mid.status == CursorStatus.READY.value
    assert mid.next_node == PhaseNode.GAME_END.value
    assert announce_n["n"] == 1
    assert ended_n["n"] == 1
    assert engine.game_state.game_ended_published is True
    assert engine.game_state.lifecycle_result == "TRAITOR"

    export = engine.game_state.to_export_dict()
    assert export["game_ended_published"] is True
    assert export["lifecycle_result"] == "TRAITOR"

    # Same-engine retry: no second announce/event; completes.
    monkeypatch.setattr(
        GameEngineAsync, "_run_game_end_async", real_end
    )  # restore real
    monkeypatch.setattr(engine.gm, "announce_finale_async", track_announce)
    monkeypatch.setattr(engine, "_publish_event_once", tracking_publish)

    result = await engine.run_lifecycle_steps_async(max_steps=1)
    assert result == "TRAITOR"
    assert announce_n["n"] == 1
    assert ended_n["n"] == 1
    assert validate_cursor(engine.game_state.phase_cursor).status == (
        CursorStatus.COMPLETED.value
    )

    # Fresh engine at READY GAME_END from export (rewind cursor for this branch).
    export2 = engine.game_state.to_export_dict()
    # Build a READY GAME_END export from pre-complete snapshot fields.
    ready_export = copy.deepcopy(export)
    restored = _reconstruct_state_from_export(ready_export)
    assert restored.game_ended_published is True
    fresh = make_engine(restored, max_days=10)
    fresh_announce = {"n": 0}

    async def fresh_track(*a, **k):
        fresh_announce["n"] += 1
        return "x"

    monkeypatch.setattr(fresh.gm, "announce_finale_async", fresh_track)
    fresh_ended = {"n": 0}
    real_fresh_publish = fresh._publish_event_once

    def fresh_publish(event_type, payload=None):
        if event_type == EventType.GAME_ENDED:
            fresh_ended["n"] += 1
        return real_fresh_publish(event_type, payload)

    monkeypatch.setattr(fresh, "_publish_event_once", fresh_publish)
    fresh_result = await fresh.run_lifecycle_steps_async(max_steps=1)
    assert fresh_result == "TRAITOR"
    assert fresh_announce["n"] == 0
    assert fresh_ended["n"] == 0
    assert validate_cursor(fresh.game_state.phase_cursor).status == (
        CursorStatus.COMPLETED.value
    )

    # COMPLETED resume returns persisted result without second announcement.
    again = await fresh.run_lifecycle_steps_async(max_steps=3)
    assert again == "TRAITOR"
    assert fresh_announce["n"] == 0
    assert fresh_ended["n"] == 0


@pytest.mark.asyncio
async def test_real_roundtable_seer_firepit_game_end_lifecycle(monkeypatch):
    """One path with real phase handlers (no firepit/rt/game_end monkeypatch)."""
    from src.traitorsim.core.enums import GamePhase
    from src.traitorsim.core.game_state import SeerDirective, SeerDirectiveStatus

    state = make_state(4)
    state.day = 2
    engine = make_engine(state, max_days=10)

    payload = initial_cursor().to_dict()
    payload.update(
        {
            "day": 2,
            "next_node": PhaseNode.ROUND_TABLE.value,
            "completed_step_count": 7,
            "status": CursorStatus.READY.value,
        }
    )
    engine.game_state.restore_phase_cursor(payload, max_days=10)
    engine.game_state.phase = GamePhase.SOCIAL
    engine._lifecycle_bootstrapped = True

    directive = SeerDirective(
        directive_id="seer-day-002",
        day=2,
        status=SeerDirectiveStatus.CANDIDATE_SELECTED,
        candidate_id="p0",
    )
    engine.game_state.seer_directives = [directive]
    p0 = engine.game_state.get_player("p0")
    assert p0 is not None
    p0.has_seer = True
    engine.game_state.seer_holder = "p0"

    class RTAgent:
        def __init__(self, player, vote_for: str):
            self.player = player
            self.tool_context = {}
            self.vote_for = vote_for

        async def make_public_roundtable_statement_async(
            self, stage, public_transcript, accusation_statement_ids=None
        ):
            others = [
                p.id
                for p in engine.game_state.alive_players
                if p.id != self.player.id
            ]
            subject = others[0] if others else self.player.id
            return {
                "subject_player_id": subject,
                "text": f"{self.player.name} makes a public case.",
                "responds_to_statement_ids": list(accusation_statement_ids or []),
            }

        async def cast_vote_async(self):
            reasoning = f"{self.player.name} votes {self.vote_for}."
            payload = {
                "target": self.vote_for,
                "reasoning": reasoning,
                "round_id": "ordinary",
            }
            self.tool_context["vote_result"] = payload
            self._last_vote_advisory = payload
            return self.vote_for

        async def choose_seer_target_async(self, directive_id, holder_id, allowed):
            return "p1" if "p1" in allowed else allowed[0]

        async def decide_finale_end_banish_async(self, *a, **k):
            return {"decision": "end", "explanation": f"{self.player.name} ends."}

        async def cast_finale_banishment_vote_async(self, *a, **k):
            return None

        async def reflect_on_day_async(self, _events):
            return None

    for p in engine.game_state.players:
        engine.player_agents[p.id] = RTAgent(
            p, vote_for="p3" if p.id != "p3" else "p2"
        )

    async def announce_banishment(*a, **k):
        return "banished"

    monkeypatch.setattr(engine.gm, "announce_banishment_async", announce_banishment)

    announce_n = {"n": 0}

    async def track_finale(winner, survivors):
        announce_n["n"] += 1
        return f"winner={winner}"

    monkeypatch.setattr(engine.gm, "announce_finale_async", track_finale)

    # Do NOT monkeypatch _run_roundtable_phase_async / firepit / game_end.
    result = await engine.run_lifecycle_steps_async(max_steps=5)

    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.status == CursorStatus.COMPLETED.value
    assert cursor.next_node == PhaseNode.GAME_END.value
    assert engine.game_state.no_murder_final_transition.active is False
    assert engine.game_state.finale.status.value == "ended"
    assert engine.game_state.finale.winner is not None
    assert result in {"TRAITOR", "FAITHFUL"}
    assert announce_n["n"] == 1
    assert engine.game_state.finale.started_emitted is True
    types = [e.get("type") for e in engine.game_state.events]
    assert "FINALE_STARTED" in types
    assert "SEER_PRIVATE_INTERACTION_COMPLETE" in types or any(
        "seer" in str(t).lower() for t in types
    )


@pytest.mark.asyncio
async def test_finale_started_canonical_append_snapshot_failure_is_retryable(
    tmp_path, monkeypatch
):
    """A canonical append followed by snapshot failure must not consume start."""
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    agents = _install_unanimous_end_scripts(engine)
    bus = EventBus(session_id="finale-start-recovery", base_dir=tmp_path)
    engine.event_bus = bus

    real_write_snapshot = bus.write_snapshot
    armed = {"value": True}

    def fail_first_snapshot(projection):
        if armed["value"]:
            armed["value"] = False
            raise OSError("snapshot after canonical append failed")
        return real_write_snapshot(projection)

    monkeypatch.setattr(bus, "write_snapshot", fail_first_snapshot)
    with pytest.raises(RuntimeError, match="FINALE_STARTED.*publication"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    assert engine.game_state.finale.status.value == "active"
    assert engine.game_state.finale.started_emitted is False
    assert sum(agent.decision_calls for agent in agents.values()) == 0
    assert [r["type"] for r in bus.read_canonical()].count("finale_started") == 1
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.status == CursorStatus.READY.value
    assert cursor.next_node == PhaseNode.FINAL_FIREPIT.value

    monkeypatch.setattr(bus, "write_snapshot", real_write_snapshot)
    await engine.run_lifecycle_steps_async(max_steps=1)
    assert engine.game_state.finale.started_emitted is True
    assert sum(agent.decision_calls for agent in agents.values()) == 4
    assert [r["type"] for r in bus.read_canonical()].count("finale_started") == 1


@pytest.mark.asyncio
async def test_finale_decision_canonical_append_snapshot_failure_does_not_recollect(
    tmp_path, monkeypatch
):
    """A committed decision is recovered, never recollected."""
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    agents = _install_unanimous_end_scripts(engine)
    bus = EventBus(session_id="finale-decision-recovery", base_dir=tmp_path)
    engine.event_bus = bus

    real_write_snapshot = bus.write_snapshot
    armed = {"value": True}

    def fail_decision_snapshot(projection):
        records = bus.read_canonical()
        if (
            armed["value"]
            and records
            and records[-1]["type"] == "finale_decision_round_published"
        ):
            armed["value"] = False
            raise OSError("decision snapshot failed")
        return real_write_snapshot(projection)

    monkeypatch.setattr(bus, "write_snapshot", fail_decision_snapshot)
    with pytest.raises(RuntimeError, match="decision.*publication"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    assert len(engine.game_state.finale.decision_rounds) == 1
    assert sum(agent.decision_calls for agent in agents.values()) == 4
    assert [r["type"] for r in bus.read_canonical()].count(
        "finale_decision_round_published"
    ) == 1
    assert engine.game_state.finale.status.value == "active"

    monkeypatch.setattr(bus, "write_snapshot", real_write_snapshot)
    await engine.run_lifecycle_steps_async(max_steps=1)
    assert sum(agent.decision_calls for agent in agents.values()) == 4
    assert engine.game_state.finale.status.value == "ended"
    assert [r["type"] for r in bus.read_canonical()].count(
        "finale_decision_round_published"
    ) == 1


@pytest.mark.asyncio
async def test_game_end_snapshot_failure_repairs_without_reannouncement(
    tmp_path, monkeypatch
):
    """Canonical GAME_ENDED may exist while snapshots/marker lag; retry is exact."""
    engine = await _real_ended_engine_at_game_end(max_days=10)
    state = engine.game_state
    bus = EventBus(session_id="game-end-recovery", base_dir=tmp_path)
    engine.event_bus = bus

    announcements = {"count": 0}

    async def announce(winner, survivors):
        announcements["count"] += 1
        return "finale"

    monkeypatch.setattr(engine.gm, "announce_finale_async", announce)
    real_write_snapshot = bus.write_snapshot
    armed = {"value": True}

    def fail_game_end_snapshot(projection):
        records = bus.read_canonical()
        if armed["value"] and records and records[-1]["type"] == "game_ended":
            armed["value"] = False
            raise OSError("game end snapshot failed")
        return real_write_snapshot(projection)

    monkeypatch.setattr(bus, "write_snapshot", fail_game_end_snapshot)
    with pytest.raises(RuntimeError, match="GAME_ENDED publication"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    assert announcements["count"] == 1
    assert state.game_ended_published is False
    assert state.game_end_announcement_completed is True
    assert [r["type"] for r in bus.read_canonical()].count("game_ended") == 1

    monkeypatch.setattr(bus, "write_snapshot", real_write_snapshot)
    result = await engine.run_lifecycle_steps_async(max_steps=1)
    assert result == "TRAITOR"
    assert announcements["count"] == 1
    assert state.game_ended_published is True
    assert [r["type"] for r in bus.read_canonical()].count("game_ended") == 1


def test_restored_lifecycle_authority_rejects_non_boolean_and_invalid_result():
    from src.traitorsim.core.game_state import FinaleState

    payload = FinaleState().to_dict()
    payload["started_emitted"] = "false"
    with pytest.raises(ValueError, match="started_emitted.*boolean"):
        FinaleState.from_dict(payload)

    payload = FinaleState().to_dict()
    payload["b6a_consumed"] = 1
    with pytest.raises(ValueError, match="b6a_consumed.*boolean"):
        FinaleState.from_dict(payload)

    state = make_state()
    with pytest.raises(ValueError, match="lifecycle_result"):
        state.restore_lifecycle_authority(
            lifecycle_result="faithful",
            game_end_announcement_completed=False,
            game_ended_published=False,
        )
    with pytest.raises(ValueError, match="game_end_announcement_completed"):
        state.restore_lifecycle_authority(
            lifecycle_result="FAITHFUL",
            game_end_announcement_completed="false",
            game_ended_published=False,
        )
    with pytest.raises(ValueError, match="published.*announcement"):
        state.restore_lifecycle_authority(
            lifecycle_result="FAITHFUL",
            game_end_announcement_completed=False,
            game_ended_published=True,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failed_type", "expected_error"),
    [
        ("finale_ballot_round_published", "ballot publication"),
        ("finalist_banished", "banishment publication"),
    ],
)
async def test_finale_banishment_publication_windows_resume_exactly_once(
    failed_type, expected_error, tmp_path, monkeypatch
):
    """Ballot and liveness publications recover after canonical-only append."""
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    agents = _install_banish_once_scripts(engine, target_id="p1")
    bus = EventBus(session_id=f"recovery-{failed_type}", base_dir=tmp_path)
    engine.event_bus = bus

    real_write_snapshot = bus.write_snapshot
    armed = {"value": True}

    def fail_selected_snapshot(projection):
        records = bus.read_canonical()
        if armed["value"] and records and records[-1]["type"] == failed_type:
            armed["value"] = False
            raise OSError(f"{failed_type} snapshot failed")
        return real_write_snapshot(projection)

    monkeypatch.setattr(bus, "write_snapshot", fail_selected_snapshot)
    with pytest.raises(RuntimeError, match=expected_error):
        await engine.run_lifecycle_steps_async(max_steps=1)

    decision_calls = sum(agent.decision_calls for agent in agents.values())
    ballot_calls = sum(agent.ballot_calls for agent in agents.values())
    assert decision_calls == 4
    assert ballot_calls == 4
    assert [r["type"] for r in bus.read_canonical()].count(failed_type) == 1
    cursor = validate_cursor(engine.game_state.phase_cursor)
    assert cursor.status == CursorStatus.READY.value
    assert cursor.next_node == PhaseNode.FINAL_FIREPIT.value

    if failed_type == "finale_ballot_round_published":
        assert state.finale.banished_player_ids == []
    else:
        assert state.finale.banished_player_ids == ["p1"]
        assert state.finale.banished_emitted_ids == []

    monkeypatch.setattr(bus, "write_snapshot", real_write_snapshot)
    await engine.run_lifecycle_steps_async(max_steps=1)
    assert sum(agent.ballot_calls for agent in agents.values()) == ballot_calls
    assert sum(agent.decision_calls for agent in agents.values()) == decision_calls + 3
    assert state.finale.banished_player_ids == ["p1"]
    assert state.finale.banished_emitted_ids == ["p1"]
    assert [r["type"] for r in bus.read_canonical()].count(failed_type) == 1


@pytest.mark.asyncio
async def test_finale_end_publication_window_resumes_exactly_once(tmp_path, monkeypatch):
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    agents = _install_unanimous_end_scripts(engine)
    bus = EventBus(session_id="finale-end-recovery", base_dir=tmp_path)
    engine.event_bus = bus

    real_write_snapshot = bus.write_snapshot
    armed = {"value": True}

    def fail_end_snapshot(projection):
        records = bus.read_canonical()
        if armed["value"] and records and records[-1]["type"] == "finale_ended":
            armed["value"] = False
            raise OSError("finale end snapshot failed")
        return real_write_snapshot(projection)

    monkeypatch.setattr(bus, "write_snapshot", fail_end_snapshot)
    with pytest.raises(RuntimeError, match="FINALE_ENDED publication"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    assert state.finale.status.value == "ended"
    assert state.finale.ended_emitted is False
    assert sum(agent.decision_calls for agent in agents.values()) == 4
    assert [r["type"] for r in bus.read_canonical()].count("finale_ended") == 1

    monkeypatch.setattr(bus, "write_snapshot", real_write_snapshot)
    await engine.run_lifecycle_steps_async(max_steps=1)
    assert state.finale.ended_emitted is True
    assert sum(agent.decision_calls for agent in agents.values()) == 4
    assert [r["type"] for r in bus.read_canonical()].count("finale_ended") == 1


@pytest.mark.asyncio
async def test_active_resume_rejects_forged_unanimous_actor_set(monkeypatch):
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    _install_unanimous_end_scripts(engine)

    def fail_after_decision_commit(_record):
        raise RuntimeError("pause after decision commit")

    monkeypatch.setattr(
        engine, "_ensure_finale_decision_published", fail_after_decision_commit
    )
    with pytest.raises(RuntimeError, match="pause after decision commit"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    record = state.finale.decision_rounds[0]
    record["eligible_voter_ids"] = ["p0"]
    record["decisions"] = [record["decisions"][0]]
    before_alive = [player.alive for player in state.players]
    with pytest.raises(ValueError, match="decision authority"):
        await engine.run_lifecycle_steps_async(max_steps=1)
    assert state.finale.status.value == "active"
    assert [player.alive for player in state.players] == before_alive


@pytest.mark.asyncio
async def test_active_resume_rejects_forged_ballot_tally_and_leader(monkeypatch):
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    _install_banish_once_scripts(engine, target_id="p1")

    def fail_after_ballot_commit(_record):
        raise RuntimeError("pause after ballot commit")

    monkeypatch.setattr(
        engine, "_ensure_finale_ballot_published", fail_after_ballot_commit
    )
    with pytest.raises(RuntimeError, match="pause after ballot commit"):
        await engine.run_lifecycle_steps_async(max_steps=1)

    ballot = state.finale.banishment_rounds[0]
    ballot["tally"] = {"p2": 4}
    ballot["highest_tied_ids"] = ["p2"]
    before_alive = [player.alive for player in state.players]
    with pytest.raises(ValueError, match="ballot authority"):
        await engine.run_lifecycle_steps_async(max_steps=1)
    assert state.finale.banished_player_ids == []
    assert [player.alive for player in state.players] == before_alive


@pytest.mark.asyncio
async def test_ended_resume_rejects_fabricated_winner_and_terminal_vector():
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    _install_unanimous_end_scripts(engine)
    winner = await engine._run_final_firepit_async()
    assert state.finale.status.value == "ended"

    state.finale.winner = Role.FAITHFUL if winner is Role.TRAITOR else Role.TRAITOR
    with pytest.raises(ValueError, match="winner"):
        await engine._run_final_firepit_async()

    state.finale.winner = winner
    record = state.finale.decision_rounds[0]
    record["eligible_voter_ids"] = ["p0"]
    record["decisions"] = [record["decisions"][0]]
    with pytest.raises(ValueError, match="decision authority"):
        await engine._run_final_firepit_async()


def test_finale_restore_rejects_unknown_banished_role_value():
    from src.traitorsim.core.game_state import FinaleState

    payload = FinaleState(
        banished_player_ids=["p0"],
        banished_true_roles={"p0": Role.FAITHFUL.value},
    ).to_dict()
    payload["banished_true_roles"]["p0"] = "observer"
    with pytest.raises(ValueError, match="banished_true_roles"):
        FinaleState.from_dict(payload)


@pytest.mark.parametrize(
    "updates",
    [
        {
            "status": "ended",
            "terminal_condition": "unanimous_end",
            "winner": None,
            "started_emitted": True,
            "b6a_consumed": True,
            "entry_day": 1,
            "initial_roster_ids": ["p0", "p1"],
        },
        {
            "status": "ended",
            "terminal_condition": "coin_flip",
            "winner": "traitor",
            "started_emitted": True,
            "b6a_consumed": True,
            "entry_day": 1,
            "initial_roster_ids": ["p0", "p1"],
        },
        {
            "status": "ended",
            "terminal_condition": "unanimous_end",
            "winner": "traitor",
            "unresolved_reason": "conflict",
            "started_emitted": True,
            "b6a_consumed": True,
            "entry_day": 1,
            "initial_roster_ids": ["p0", "p1"],
        },
        {
            "status": "active",
            "ended_emitted": True,
            "started_emitted": True,
            "b6a_consumed": True,
            "entry_day": 1,
            "initial_roster_ids": ["p0", "p1"],
        },
        {"status": "not_started", "started_emitted": True},
    ],
)
def test_finale_restore_rejects_impossible_status_marker_terminal_combinations(updates):
    from src.traitorsim.core.game_state import FinaleState

    payload = FinaleState().to_dict()
    payload.update(updates)
    with pytest.raises(ValueError, match="finale.*authority|combination"):
        FinaleState.from_dict(payload)


@pytest.mark.asyncio
async def test_ended_resume_rejects_banished_role_mismatching_authoritative_player():
    state = _finale_ready_state()
    engine = make_engine(state, max_days=10)
    engine.game_state.restore_phase_cursor(_cursor_at_final_firepit(), max_days=10)
    _install_banish_once_scripts(engine, target_id="p1")
    await engine.run_lifecycle_steps_async(max_steps=1)
    assert state.finale.status.value == "ended"
    assert state.finale.banished_player_ids

    player_id = state.finale.banished_player_ids[0]
    player = state.get_player(player_id)
    assert player is not None
    state.finale.banished_true_roles[player_id] = (
        Role.TRAITOR.value
        if player.role is not Role.TRAITOR
        else Role.FAITHFUL.value
    )
    with pytest.raises(ValueError, match="banished.*role.*authority"):
        await engine._run_final_firepit_async()

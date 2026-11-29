"""Focused Gate B6a tests for the Seer/no-murder transition authority."""

import asyncio
import json
import math
from copy import deepcopy

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    GameState,
    Player,
    RecruitmentMode,
    RecruitmentStatus,
    SeerDirectiveStatus,
    ShieldGrantRequest,
    ShieldGrantStatus,
    ShieldVisibility,
    TrustMatrix,
)
from src.traitorsim.mcp.game_tools import choose_seer_target, get_game_state
from src.traitorsim.missions import (
    CabinCreepiesMission,
    CrossbowMission,
    FuneralMission,
    LaserHeistMission,
)
from src.traitorsim.missions.base import MissionResult


class SeerAgent:
    def __init__(self, player, answer=None, *, error=False):
        self.player = player
        self.answer = answer
        self.error = error
        self.calls = []
        self.tool_context = {}

    async def choose_seer_target_async(
        self, directive_id, holder_id, allowed_target_ids
    ):
        self.calls.append((directive_id, holder_id, list(allowed_target_ids)))
        if self.error:
            raise RuntimeError("offline")
        return self.answer


class QuietGM:
    async def describe_mission_async(self, *args, **kwargs):
        return ""

    async def announce_mission_result_async(self, *args, **kwargs):
        return ""

    async def announce_banishment_async(self, *args, **kwargs):
        return "banished"


class FixedMission:
    result = None

    def __init__(self, state, config):
        self.state = state

    def execute(self):
        return self.result


def make_state(*, day=8, alive=5):
    roles = [Role.FAITHFUL, Role.TRAITOR, Role.FAITHFUL, Role.FAITHFUL, Role.FAITHFUL]
    state = GameState(day=day)
    state.players = [
        Player(id=f"p{i}", name=f"P{i}", role=roles[i], alive=i < alive)
        for i in range(5)
    ]
    state.trust_matrix = TrustMatrix([player.id for player in state.players])
    return state


def make_engine(state, *, enable_seer=True):
    engine = GameEngineAsync(
        GameConfig(
            total_players=5,
            num_traitors=1,
            enable_seer=enable_seer,
            # Gate B6a pins explicit-only Seer authority; the D1 Seer policy
            # (tests/test_director_boundary_policies_d1.py) is switched off.
            director_seer_policy=False,
            enable_event_log=False,
            voice_mode="disabled",
        )
    )
    engine.game_state = state
    engine.gm = QuietGM()
    engine.player_agents = {player.id: SeerAgent(player) for player in state.players}
    return engine


def schedule(engine, day=None):
    return engine.schedule_seer_directive(
        day=engine.game_state.day if day is None else day
    )


def select(engine, scores):
    directive = engine.game_state.seer_directives[0]
    engine.game_state.phase = GamePhase.MISSION
    engine._select_seer_candidate_from_mission(
        directive, scores, [player.id for player in engine.game_state.alive_players]
    )
    return directive


def enter_post_banishment(state):
    state.phase = GamePhase.ROUNDTABLE


def active_context(state, holder="p0"):
    state.phase = GamePhase.ROUNDTABLE
    player = state.get_player(holder)
    return {
        "player_id": holder,
        "player": player,
        "game_state": state,
        "active_seer_directive": {
            "directive_id": "seer-day-008",
            "day": 8,
            "holder_id": holder,
            "allowed_target_ids": ["p1", "p2", "p3", "p4"],
        },
    }


def test_no_calendar_day_automatically_creates_or_awards_seer(monkeypatch):
    state = make_state(day=99)
    engine = make_engine(state)
    FixedMission.result = MissionResult(
        success=True,
        earnings=1,
        performance_scores={player.id: 1.0 for player in state.alive_players},
    )
    monkeypatch.setattr(
        "src.traitorsim.core.game_engine_async.random.choice", lambda _: FixedMission
    )
    monkeypatch.setattr(
        engine.gm, "describe_mission_async", lambda *a: asyncio.sleep(0, result="")
    )
    monkeypatch.setattr(
        engine.gm,
        "announce_mission_result_async",
        lambda *a: asyncio.sleep(0, result=""),
    )
    monkeypatch.setattr(
        engine, "_parallel_reflection_async", lambda *a: asyncio.sleep(0)
    )

    asyncio.run(engine._run_mission_phase_async())

    assert state.seer_directives == []
    assert state.seer_history == []
    assert state.seer_holder is None
    assert all(not player.has_seer for player in state.players)


@pytest.mark.parametrize("bad_day", [True, 7, "8", 8.5, None])
def test_schedule_rejects_malformed_or_past_atomically(bad_day):
    state = make_state()
    engine = make_engine(state)
    before = deepcopy(state.to_export_dict())
    with pytest.raises(ValueError):
        engine.schedule_seer_directive(day=bad_day)
    assert state.to_export_dict() == before


def test_schedule_rejects_disabled_duplicate_post_mission_and_transition_atomically():
    disabled = make_engine(make_state(), enable_seer=False)
    with pytest.raises(ValueError, match="disabled"):
        schedule(disabled)

    state = make_state()
    engine = make_engine(state)
    directive = schedule(engine)
    assert directive.directive_id == "seer-day-008"
    assert directive.status is SeerDirectiveStatus.SCHEDULED
    before = deepcopy(state.to_export_dict())
    with pytest.raises(ValueError):
        schedule(engine, 9)
    assert state.to_export_dict() == before

    other = make_engine(make_state())
    other.game_state.phase = GamePhase.MISSION
    with pytest.raises(ValueError):
        schedule(other)
    other.game_state.no_murder_final_transition.active = True
    other.game_state.phase = GamePhase.BREAKFAST
    with pytest.raises(ValueError):
        schedule(other)


@pytest.mark.parametrize(
    "scores",
    [
        {},
        {"p0": 1.0},
        {"p0": 1.0, "p1": 0.5, "p2": 0.4, "p3": 0.3, "p4": math.nan},
        {"p0": 1.0, "p1": 0.5, "p2": 0.4, "p3": 0.3, "p4": True},
        {"p0": 1.0, "p1": 0.5, "p2": 0.4, "p3": 0.3, "p4": 0.2, "x": 0.1},
    ],
)
def test_relevant_mission_scores_fail_closed(scores):
    state = make_state()
    engine = make_engine(state)
    directive = schedule(engine)
    before_players = deepcopy([(p.id, p.has_seer) for p in state.players])
    with pytest.raises(ValueError):
        select(engine, scores)
    assert [(p.id, p.has_seer) for p in state.players] == before_players
    assert directive.candidate_id is None
    assert state.seer_holder is None


def test_tied_highest_uses_stable_id_and_records_complete_tie():
    state = make_state()
    engine = make_engine(state)
    schedule(engine)
    directive = select(engine, {"p0": 0.8, "p1": 0.9, "p2": 0.9, "p3": 0.2, "p4": 0.1})
    assert directive.candidate_id == "p1"
    assert directive.tied_highest_ids == ["p1", "p2"]
    assert directive.tie_policy == "highest_score_then_stable_player_id"
    assert directive.status is SeerDirectiveStatus.CANDIDATE_SELECTED
    assert state.seer_holder is None
    assert all(not player.has_seer for player in state.players)


def test_unscheduled_mission_cannot_select_candidate():
    state = make_state()
    engine = make_engine(state)
    assert engine._current_seer_directive_for_mission() is None
    assert state.seer_directives == []


def test_candidate_cannot_call_mcp_before_vesting():
    state = make_state()
    context = active_context(state)
    result = choose_seer_target(
        {"directive_id": "seer-day-008", "target_player_id": "p1"}, context
    )
    assert result["isError"] is True
    assert "seer_target_result" not in context


@pytest.mark.asyncio
async def test_banished_candidate_gets_no_reveal_but_transition_activates():
    state = make_state()
    engine = make_engine(state)
    directive = schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    state.get_player("p0").alive = False
    state.banished_players.append("P0")
    enter_post_banishment(state)

    await engine._complete_seer_post_banishment_async("p0")

    assert directive.status is SeerDirectiveStatus.NO_VEST
    assert directive.resolution_reason == "candidate_banished_no_vest"
    assert directive.selected_target_id is None
    assert state.seer_private_knowledge == {}
    assert state.no_murder_final_transition.active is True
    assert state.no_murder_final_transition.winner is None


@pytest.mark.asyncio
async def test_survivor_gets_exactly_one_truthful_private_reveal_and_public_event_is_role_free():
    state = make_state()
    engine = make_engine(state)
    directive = schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    engine.player_agents["p0"].answer = "p1"
    state.get_player("p4").alive = False
    enter_post_banishment(state)

    await engine._complete_seer_post_banishment_async("p4")

    assert directive.status is SeerDirectiveStatus.RESOLVED
    assert directive.selected_target_id == "p1"
    assert directive.private_reveal_result == "traitor"
    assert state.private_knowledge_for("p0")["seer_reveals"] == [
        {"directive_id": "seer-day-008", "target_player_id": "p1", "role": "traitor"}
    ]
    for viewer in ("p1", "p2", "p3", "p4"):
        assert "seer_reveals" not in state.private_knowledge_for(viewer)
    event = state.events[-1]
    assert event["type"] == "SEER_PRIVATE_INTERACTION_COMPLETE"
    assert event["target"] is None
    assert "p1" not in json.dumps(event)
    assert "p0" not in json.dumps(event)
    assert "traitor" not in json.dumps(event).lower()
    assert state.seer_holder is None
    assert all(not p.has_seer for p in state.players)
    assert all(not agent.tool_context for agent in engine.player_agents.values())


@pytest.mark.parametrize(
    "caller,target,mutate",
    [
        ("p2", "p1", lambda state: None),
        ("p0", "p0", lambda state: None),
        ("p0", "unknown", lambda state: None),
        ("p0", "p4", lambda state: setattr(state.get_player("p4"), "alive", False)),
        ("p0", "p1", lambda state: setattr(state, "phase", GamePhase.SOCIAL)),
    ],
)
def test_seer_mcp_rejects_wrong_dead_self_unknown_stale_callers(caller, target, mutate):
    state = make_state()
    holder = state.get_player("p0")
    holder.has_seer = True
    state.seer_holder = holder.name
    context = active_context(state, caller)
    mutate(state)
    result = choose_seer_target(
        {"directive_id": "seer-day-008", "target_player_id": target}, context
    )
    assert result["isError"] is True
    assert "seer_target_result" not in context


def test_seer_mcp_duplicate_invalidates_action():
    state = make_state()
    engine = make_engine(state)
    schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    state.get_player("p0").has_seer = True
    state.seer_holder = "P0"
    context = active_context(state)
    args = {"directive_id": "seer-day-008", "target_player_id": "p1"}
    assert "isError" not in choose_seer_target(args, context)
    assert choose_seer_target(args, context)["isError"] is True
    assert "seer_target_result" not in context


@pytest.mark.parametrize(
    "fault", ["missing", "status", "day", "candidate", "allowed", "result"]
)
def test_seer_mcp_forged_or_stale_authority_is_rejected(fault):
    state = make_state()
    engine = make_engine(state)
    directive = schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    state.get_player("p0").has_seer = True
    state.seer_holder = "P0"
    context = active_context(state)
    if fault == "missing":
        state.seer_directives.clear()
    elif fault == "status":
        directive.status = SeerDirectiveStatus.SCHEDULED
    elif fault == "day":
        directive.day = 7
    elif fault == "candidate":
        directive.candidate_id = "p2"
    elif fault == "allowed":
        context["active_seer_directive"]["allowed_target_ids"].remove("p4")
    else:
        directive.selected_target_id = "p1"
        directive.private_reveal_result = "traitor"
    result = choose_seer_target(
        {"directive_id": "seer-day-008", "target_player_id": "p1"}, context
    )
    assert result["isError"] is True
    assert context["seer_action_invalid"] is True
    assert "seer_target_result" not in context


def test_invalid_first_seer_call_poisoned_and_cannot_be_repaired():
    state = make_state()
    engine = make_engine(state)
    schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    state.get_player("p0").has_seer = True
    state.seer_holder = "P0"
    context = active_context(state)
    bad = {"directive_id": "seer-day-008", "target_player_id": "p0"}
    good = {"directive_id": "seer-day-008", "target_player_id": "p1"}
    assert choose_seer_target(bad, context)["isError"] is True
    assert choose_seer_target(good, context)["isError"] is True
    assert "seer_target_result" not in context


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["earnings", "scores", "shield"])
async def test_relevant_mission_candidate_commit_is_atomic(monkeypatch, fault):
    state = make_state()
    engine = make_engine(state)
    directive = schedule(engine)
    scores = {player.id: 0.5 for player in state.alive_players}
    result = MissionResult(success=True, earnings=10, performance_scores=scores)
    if fault == "earnings":
        result.earnings = math.nan
    elif fault == "scores":
        result.performance_scores = {}
    else:
        result.shield_grants = [object()]
    FixedMission.result = result
    monkeypatch.setattr(
        "src.traitorsim.core.game_engine_async.random.choice", lambda _: FixedMission
    )
    before_pot = state.prize_pot
    before_shields = deepcopy(state.shield_grants)
    before_events = deepcopy(state.events)

    with pytest.raises(ValueError):
        await engine._run_mission_phase_async()

    assert directive.status is SeerDirectiveStatus.SCHEDULED
    assert directive.candidate_id is None
    assert directive.tied_highest_ids == []
    assert directive.tie_policy is None
    assert directive.selection_reason is None
    assert state.prize_pot == before_pot
    assert state.shield_grants == before_shields
    assert state.events == before_events


@pytest.mark.asyncio
async def test_missing_agent_uses_suspicion_then_id_fallback_and_cleans_context():
    state = make_state()
    engine = make_engine(state)
    schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    state.trust_matrix.update_suspicion("p0", "p2", 0.4)
    state.trust_matrix.update_suspicion("p0", "p3", 0.4)
    engine.player_agents.pop("p0")
    state.get_player("p4").alive = False
    enter_post_banishment(state)

    await engine._complete_seer_post_banishment_async("p4")

    assert state.seer_directives[0].selected_target_id == "p2"
    assert (
        state.seer_directives[0].selection_reason
        == "fallback_suspicion_then_stable_player_id"
    )
    assert all(not agent.tool_context for agent in engine.player_agents.values())


@pytest.mark.asyncio
async def test_failure_after_temporary_vesting_cleans_and_records_no_completion(
    monkeypatch,
):
    state = make_state()
    engine = make_engine(state)
    directive = schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    engine.player_agents["p0"].answer = None
    state.get_player("p4").alive = False
    enter_post_banishment(state)

    def fail_after_vest(*_args):
        raise RuntimeError("forced post-vest failure")

    monkeypatch.setattr(engine, "_seer_fallback_target", fail_after_vest)
    with pytest.raises(RuntimeError, match="forced post-vest failure"):
        await engine._complete_seer_post_banishment_async("p4")

    assert directive.status is SeerDirectiveStatus.CANDIDATE_SELECTED
    assert directive.selected_target_id is None
    assert directive.private_reveal_result is None
    assert state.seer_private_knowledge == {}
    assert state.seer_history == []
    assert state.seer_holder is None
    assert all(not player.has_seer for player in state.players)
    assert all(not agent.tool_context for agent in engine.player_agents.values())
    assert state.no_murder_final_transition.active is False


@pytest.mark.asyncio
async def test_transition_cancels_recruitment_expires_current_shield_and_blocks_night():
    state = make_state()
    engine = make_engine(state)
    schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    engine.player_agents["p0"].answer = "p1"
    recruitment = state.schedule_recruitment_directive(
        night=8,
        mode=RecruitmentMode.SOLE_TRAITOR_ULTIMATUM,
        target_player_id="p2",
        enabled=True,
    )
    state.apply_shield_grants(
        [ShieldGrantRequest("p2", 8, ShieldVisibility.PRIVATE)],
        awarded_day=8,
        maximum_holders=22,
    )
    state.get_player("p4").alive = False
    enter_post_banishment(state)

    await engine._complete_seer_post_banishment_async("p4")

    assert recruitment.status is RecruitmentStatus.REJECTED
    assert recruitment.resolution["status"] == "cancelled_no_murder_final_transition"
    assert state.shield_grants[0].status is ShieldGrantStatus.EXPIRED
    assert state.shield_grants[0].resolution_reason == "no_murder_final_transition"
    before = deepcopy(state.to_export_dict())
    with pytest.raises(RuntimeError, match="final-firepit"):
        await engine._run_turret_phase_async()
    with pytest.raises(ValueError, match="transition"):
        engine.schedule_recruitment_directive(
            night=8, mode="sole_traitor_ultimatum", target_player_id="p3"
        )
    assert state.to_export_dict() == before
    assert state.murder_decision_history == []
    assert state.last_murder_victim is None


def test_transition_roster_records_match_and_no_winner_and_gt_four_fails_closed():
    state = make_state(alive=4)
    state.activate_no_murder_final_transition(reason="seer_post_banishment_complete")
    transition = state.no_murder_final_transition
    assert transition.surviving_roster_ids == ["p0", "p1", "p2", "p3"]
    assert transition.target_roster == 4
    assert transition.target_match is True
    assert transition.winner is None
    assert state.phase is GamePhase.FINAL_FIREPIT

    premature = make_state(alive=5)
    with pytest.raises(ValueError, match="premature"):
        premature.activate_no_murder_final_transition(reason="test")
    assert premature.no_murder_final_transition.active is False
    assert premature.no_murder_final_transition.observed_roster_ids == [
        "p0",
        "p1",
        "p2",
        "p3",
        "p4",
    ]
    assert premature.no_murder_final_transition.winner is None


def test_false_reveal_typed_event_omits_role():
    state = make_state()
    engine = make_engine(state)
    captured = []
    engine.event_bus = type(
        "Bus",
        (),
        {
            "session_id": "x",
            "emit": lambda self, kind, **kw: captured.append(kw["payload"]),
            "write_snapshot": lambda *a: None,
        },
    )()
    engine._emit_event(
        __import__(
            "src.traitorsim.events", fromlist=["EventType"]
        ).EventType.PLAYER_BANISHED,
        {"player_id": "p0", "role": "traitor", "role_revealed": False},
    )
    assert captured == [{"player_id": "p0", "role_revealed": False}]


@pytest.mark.asyncio
async def test_ordinary_low_roster_roundtable_still_reveals_role(monkeypatch):
    state = make_state(alive=3)
    engine = make_engine(state)
    announced = []

    async def announce(name, role, counts, day, **kwargs):
        announced.append(role)
        return "banished"

    monkeypatch.setattr(engine.gm, "announce_banishment_async", announce)
    monkeypatch.setattr(
        engine, "_run_public_deliberation_async", lambda: asyncio.sleep(0, result=[])
    )
    monkeypatch.setattr(
        engine,
        "_collect_votes_parallel_async",
        lambda **kwargs: asyncio.sleep(0, result={"p0": "p1", "p2": "p1"}),
    )
    monkeypatch.setattr(
        engine,
        "_resolve_vote_tie_async",
        lambda counts, votes: asyncio.sleep(
            0,
            result=(
                "p1",
                votes,
                {"revote_triggered": False, "random_resolution": False},
            ),
        ),
    )
    monkeypatch.setattr(
        engine, "_parallel_reflection_async", lambda *a: asyncio.sleep(0)
    )

    await engine._run_roundtable_phase_async()

    assert announced == ["traitor"]
    assert state.get_player("p1").alive is False


@pytest.mark.asyncio
async def test_ordinary_roundtable_vests_after_banishment_and_transitions_before_night(
    monkeypatch,
):
    state = make_state()
    engine = make_engine(state)
    directive = schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    observations = []

    async def choose(*args):
        observations.append(
            (state.get_player("p4").alive, state.get_player("p0").has_seer, state.phase)
        )
        return "p1"

    engine.player_agents["p0"].choose_seer_target_async = choose
    monkeypatch.setattr(
        engine, "_run_public_deliberation_async", lambda: asyncio.sleep(0, result=[])
    )
    monkeypatch.setattr(
        engine,
        "_collect_votes_parallel_async",
        lambda **kwargs: asyncio.sleep(0, result={"p0": "p4", "p1": "p4"}),
    )
    monkeypatch.setattr(
        engine,
        "_resolve_vote_tie_async",
        lambda counts, votes: asyncio.sleep(
            0,
            result=(
                "p4",
                votes,
                {"revote_triggered": False, "random_resolution": False},
            ),
        ),
    )

    await engine._run_roundtable_phase_async()

    assert observations == [(False, True, GamePhase.ROUNDTABLE)]
    assert directive.status is SeerDirectiveStatus.RESOLVED
    assert state.no_murder_final_transition.active is True
    assert state.phase is GamePhase.FINAL_FIREPIT
    assert state.murder_decision_history == []
    with pytest.raises(RuntimeError, match="Turret"):
        await engine._run_turret_phase_async()


def test_future_directive_waits_and_missed_directive_fails_closed():
    state = make_state(day=8)
    engine = make_engine(state)
    directive = schedule(engine, day=9)
    state.phase = GamePhase.MISSION
    assert engine._current_seer_directive_for_mission() is None
    assert directive.status is SeerDirectiveStatus.SCHEDULED
    state.day = 10
    with pytest.raises(ValueError, match="missed"):
        engine._current_seer_directive_for_mission()
    assert directive.status is SeerDirectiveStatus.REJECTED
    assert directive.candidate_id is None


def test_host_export_json_roundtrip_and_contestant_projection_secrecy():
    state = make_state()
    engine = make_engine(state)
    directive = schedule(engine)
    select(engine, {"p0": 1.0, "p1": 0.1, "p2": 0.2, "p3": 0.3, "p4": 0.4})
    directive.private_reveal_result = "traitor"
    exported = state.to_export_dict()
    assert json.loads(json.dumps(exported)) == exported
    public = json.loads(get_game_state({}, active_context(state))["content"][0]["text"])
    assert "private_reveal_result" not in json.dumps(public)
    living = {item["id"]: item for item in public["alive_players"]}
    assert all("role" not in item for item in living.values())


@pytest.mark.parametrize(
    "mission_class",
    [LaserHeistMission, CrossbowMission, FuneralMission, CabinCreepiesMission],
)
def test_mission_calculation_path_is_role_neutral_under_controlled_randomness(
    mission_class,
):
    config = GameConfig(total_players=2, num_traitors=1)

    def run(role):
        state = GameState()
        state.players = [
            Player(id="same", name="Same", role=role),
            Player(id="other", name="Other", role=Role.FAITHFUL),
        ]
        state.trust_matrix = TrustMatrix(["same", "other"])
        import random

        random.seed(12345)
        result = mission_class(state, config).execute()
        return result, state.trust_matrix.matrix.tolist()

    faithful, faithful_trust = run(Role.FAITHFUL)
    traitor, traitor_trust = run(Role.TRAITOR)
    assert faithful == traitor
    assert faithful_trust == traitor_trust


def test_four_mission_sources_have_no_role_conditioned_or_sabotage_semantics():
    from pathlib import Path

    root = Path(__file__).parents[1] / "src" / "traitorsim" / "missions"
    forbidden = ("Role.TRAITOR", "sabotag", "traitor coordination", "traitor faking")
    for filename in (
        "laser_heist.py",
        "crossbow.py",
        "funeral.py",
        "cabin_creepies.py",
    ):
        lowered = (root / filename).read_text(encoding="utf-8").lower()
        for token in forbidden:
            assert token.lower() not in lowered, (filename, token)

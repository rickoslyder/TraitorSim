"""Focused Gate B3 tests for authoritative Shield lifecycle and knowledge."""

import json
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    GameState,
    Player,
    ShieldGrantRequest,
    ShieldGrantStatus,
    ShieldVisibility,
)
from src.traitorsim.mcp.game_tools import get_game_state
from src.traitorsim.missions.base import MissionResult
from src.traitorsim.missions.skill_check import SkillCheckMission


def make_state(day=4):
    state = GameState(day=day)
    state.players = [
        Player(id="traitor", name="Tess", role=Role.TRAITOR),
        Player(id="faithful_a", name="Ada", role=Role.FAITHFUL),
        Player(id="faithful_b", name="Ben", role=Role.FAITHFUL),
        Player(id="faithful_c", name="Cy", role=Role.FAITHFUL),
        Player(id="dead", name="Dee", role=Role.FAITHFUL, alive=False),
    ]
    return state


def request(holder, *, day=4, visibility=ShieldVisibility.PRIVATE):
    return ShieldGrantRequest(
        holder_id=holder,
        designated_murder_day=day,
        visibility=visibility,
    )


def decode_tool(state, viewer):
    result = get_game_state({}, {"game_state": state, "player_id": viewer})
    return json.loads(result["content"][0]["text"])


class MurderAgent:
    def __init__(self, player, target):
        self.player = player
        self.target = target
        self.tool_context = {}

    async def choose_murder_victim_async(self, **_kwargs):
        return self.target


def make_engine(state, target="faithful_a", *, shields=True):
    engine = GameEngineAsync(
        GameConfig(
            total_players=len(state.players),
            num_traitors=1,
            enable_shields=shields,
            mission_shield_rate=1.0,
            mission_failure_rate=0.0,
            enable_death_list=False,
            # Not a Seer test: keep the D1 Seer policy out of mission scoring.
            director_seer_policy=False,
            enable_event_log=False,
            voice_mode="disabled",
        )
    )
    engine.game_state = state
    engine.player_agents = {
        player.id: MurderAgent(player, target) for player in state.players
    }
    return engine


def test_skill_check_awards_unique_high_score_role_neutrally(monkeypatch):
    state = make_state()
    uniform = Mock(side_effect=[1.3, 0.7, 0.8, 0.9])
    monkeypatch.setattr("src.traitorsim.missions.skill_check.random.uniform", uniform)

    result = SkillCheckMission(state, GameConfig(enable_shields=True, mission_shield_rate=1.0, mission_failure_rate=0.0)).execute()

    assert result.shield_winner == "traitor"
    assert result.shield_grants == []
    assert "dead" not in result.performance_scores
    assert uniform.call_args_list == [call(0.7, 1.3)] * 4


def test_skill_check_rounded_score_tie_uses_smallest_player_id(monkeypatch):
    state = make_state()
    monkeypatch.setattr(
        "src.traitorsim.missions.skill_check.random.uniform",
        Mock(side_effect=[0.7, 1.01, 1.02, 0.8]),
    )

    result = SkillCheckMission(state, GameConfig(enable_shields=True, mission_shield_rate=1.0, mission_failure_rate=0.0)).execute()

    assert result.performance_scores["faithful_a"] == 0.43
    assert result.performance_scores["faithful_b"] == 0.43
    assert result.shield_winner == "faithful_a"


def test_skill_check_does_not_award_when_shields_disabled(monkeypatch):
    state = make_state()
    uniform = Mock(return_value=1.0)
    monkeypatch.setattr("src.traitorsim.missions.skill_check.random.uniform", uniform)

    result = SkillCheckMission(state, GameConfig(enable_shields=False)).execute()

    assert result.shield_winner is None
    assert len(result.performance_scores) == 4
    assert uniform.call_args_list == [call(0.7, 1.3)] * 4


def test_skill_check_empty_roster_is_safe_and_awards_no_shield(monkeypatch):
    state = GameState(day=4)
    uniform = Mock()
    monkeypatch.setattr("src.traitorsim.missions.skill_check.random.uniform", uniform)

    result = SkillCheckMission(state, GameConfig(enable_shields=True, mission_shield_rate=1.0, mission_failure_rate=0.0)).execute()

    assert result.shield_winner is None
    assert result.performance_scores == {}
    assert result.earnings == 0
    assert result.success is False
    uniform.assert_not_called()


def test_explicit_zero_grants_is_valid_and_creates_no_holder():
    state = make_state()
    assert state.apply_shield_grants([], awarded_day=4, maximum_holders=22) == []
    assert state.shield_grants == []
    assert state.shield_holder is None
    assert not any(player.has_shield for player in state.players)


def test_one_public_grant_is_public_and_known_to_holder():
    state = make_state()
    grants = state.apply_shield_grants(
        [request("faithful_a", visibility=ShieldVisibility.PUBLIC)],
        awarded_day=4,
        maximum_holders=22,
    )
    assert grants[0].holder_id == "faithful_a"
    assert state.public_shield_grants()[0]["holder_id"] == "faithful_a"
    assert (
        state.private_knowledge_for("faithful_a")["shield_grants"][0]["holder_id"]
        == "faithful_a"
    )


def test_mixed_visibility_many_grants_are_deterministic_and_json_serializable():
    state = make_state()
    state.apply_shield_grants(
        [
            request("faithful_c", day=5),
            request("faithful_b", visibility=ShieldVisibility.PUBLIC),
            request("faithful_a"),
        ],
        awarded_day=4,
        maximum_holders=22,
    )
    assert [grant.holder_id for grant in state.shield_grants] == [
        "faithful_a",
        "faithful_b",
        "faithful_c",
    ]
    assert [grant.grant_id for grant in state.shield_grants] == sorted(
        grant.grant_id for grant in state.shield_grants
    )
    json.dumps(state.to_export_dict())


def test_private_identity_is_hidden_from_other_faithful_traitor_and_unknown_mcp():
    state = make_state()
    state.apply_shield_grants(
        [request("faithful_a")], awarded_day=4, maximum_holders=22
    )
    for viewer in ("faithful_b", "traitor", "unknown"):
        view = decode_tool(state, viewer)
        shield_view = {
            "public_shield_grants": view["public_shield_grants"],
            "private_shield_grants": view["private_knowledge"].get("shield_grants", []),
        }
        assert "faithful_a" not in json.dumps(shield_view)
        assert "Ada" not in json.dumps(shield_view)


def test_private_holder_knows_own_grant():
    state = make_state()
    state.apply_shield_grants(
        [request("faithful_a")], awarded_day=4, maximum_holders=22
    )
    knowledge = state.private_knowledge_for("faithful_a")
    assert knowledge["shield_grants"][0]["visibility"] == "private"
    assert "faithful_a" in json.dumps(decode_tool(state, "faithful_a"))


@pytest.mark.parametrize(
    "batch,maximum",
    [
        ([{"holder_id": "faithful_a"}], 22),
        ([request("faithful_a"), request("faithful_a")], 22),
        ([request("dead")], 22),
        ([request("missing")], 22),
        ([request("faithful_a", visibility="friends")], 22),
        ([request("faithful_a", day=3)], 22),
        ([request("faithful_a"), request("faithful_b")], 1),
    ],
)
def test_invalid_batches_fail_atomically(batch, maximum):
    state = make_state()
    before = state.to_export_dict()
    with pytest.raises(ValueError):
        state.apply_shield_grants(batch, awarded_day=4, maximum_holders=maximum)
    assert state.to_export_dict() == before


def test_disabled_shields_ignore_grants_and_clear_stale_compatibility_mirrors():
    state = make_state()
    state.get_player("faithful_a").has_shield = True
    state.shield_holder = "Ada"
    assert (
        state.apply_shield_grants(
            [request("faithful_a")],
            awarded_day=4,
            maximum_holders=22,
            enabled=False,
        )
        == []
    )
    assert state.shield_grants == []
    assert state.shield_holder is None
    assert not state.get_player("faithful_a").has_shield


def test_single_shield_winner_compatibility_normalizes_deterministically():
    engine = make_engine(make_state())
    result = MissionResult(success=True, earnings=0, shield_winner="faithful_b")
    normalized = engine._normalize_mission_shield_requests(result)
    assert normalized == [
        ShieldGrantRequest(
            holder_id="faithful_b",
            designated_murder_day=4,
            visibility=ShieldVisibility.PRIVATE,
        )
    ]


@pytest.mark.asyncio
async def test_shielded_faithful_remains_eligible_and_selected_target_survives():
    state = make_state()
    state.apply_shield_grants(
        [request("faithful_a")], awarded_day=4, maximum_holders=22
    )
    engine = make_engine(state, target="faithful_a")
    await engine._run_turret_phase_async()
    decision = state.murder_decision_history[-1]
    assert "faithful_a" in decision["eligible_target_ids"]
    assert decision["selected_target_id"] == "faithful_a"
    assert state.get_player("faithful_a").alive
    assert state.last_murder_victim is None
    assert state.murdered_players == []
    grant = state.shield_grants[0]
    assert grant.status is ShieldGrantStatus.CONSUMED
    assert grant.resolution_reason == "protected_murder_attempt"
    assert decision["shield_resolution"][0]["status"] == "consumed"


@pytest.mark.asyncio
async def test_non_target_current_grants_expire_after_successful_murder():
    state = make_state()
    state.apply_shield_grants(
        [request("faithful_b")], awarded_day=4, maximum_holders=22
    )
    await make_engine(state, target="faithful_a")._run_turret_phase_async()
    assert not state.get_player("faithful_a").alive
    assert state.shield_grants[0].status is ShieldGrantStatus.EXPIRED
    assert state.shield_grants[0].resolution_reason == "cycle_completed_not_targeted"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["no_target", "no_traitor"])
async def test_all_current_grants_expire_without_target_or_traitor(mode):
    state = make_state()
    state.apply_shield_grants(
        [request("faithful_a"), request("faithful_b")],
        awarded_day=4,
        maximum_holders=22,
    )
    if mode == "no_target":
        for player in state.alive_faithful:
            player.alive = False
    else:
        state.get_player("traitor").alive = False
    await make_engine(state)._run_turret_phase_async()
    assert {grant.status for grant in state.shield_grants} == {
        ShieldGrantStatus.EXPIRED
    }
    assert state.murder_decision_history[-1]["shield_resolution"]


@pytest.mark.asyncio
async def test_future_grant_neither_protects_nor_expires_early():
    state = make_state()
    state.apply_shield_grants(
        [request("faithful_a", day=5)], awarded_day=4, maximum_holders=22
    )
    await make_engine(state, target="faithful_a")._run_turret_phase_async()
    assert not state.get_player("faithful_a").alive
    assert state.shield_grants[0].status is ShieldGrantStatus.PENDING


def test_shield_does_not_block_banishment_and_votes_do_not_create_grants():
    state = make_state()
    state.apply_shield_grants(
        [request("faithful_a")], awarded_day=4, maximum_holders=22
    )
    state.vote_history.append({"traitor": "faithful_b"})
    state.get_player("faithful_a").alive = False
    state.banished_players.append("Ada")
    assert len(state.shield_grants) == 1
    assert state.shield_grants[0].status is ShieldGrantStatus.PENDING


@pytest.mark.asyncio
async def test_resolved_grant_and_compatibility_boolean_cannot_protect_later_murder():
    state = make_state()
    state.apply_shield_grants(
        [request("faithful_a")], awarded_day=4, maximum_holders=22
    )
    await make_engine(state)._run_turret_phase_async()
    state.day = 5
    state.get_player("faithful_a").has_shield = True
    await make_engine(state)._run_turret_phase_async()
    assert not state.get_player("faithful_a").alive
    assert state.last_murder_victim == "Ada"


def test_private_award_event_is_public_safe_and_mirrors_are_synchronized():
    state = make_state()
    state.apply_shield_grants(
        [request("faithful_b"), request("faithful_a")],
        awarded_day=4,
        maximum_holders=22,
    )
    event_text = json.dumps(state.events)
    assert "faithful_a" not in event_text and "faithful_b" not in event_text
    assert "Ada" not in event_text and "Ben" not in event_text
    assert state.shield_holder == "Ada"
    assert state.get_player("faithful_a").has_shield
    assert state.get_player("faithful_b").has_shield
    state.get_player("faithful_c").has_shield = True
    assert state.active_shield_grant_for("faithful_c", 4) is None


def test_host_export_and_all_mcp_views_are_json_serializable():
    state = make_state()
    state.apply_shield_grants(
        [
            request("faithful_a"),
            request("faithful_b", visibility=ShieldVisibility.PUBLIC),
        ],
        awarded_day=4,
        maximum_holders=22,
    )
    json.dumps(state.to_export_dict())
    for viewer in ("faithful_a", "faithful_b", "traitor", "unknown"):
        json.dumps(decode_tool(state, viewer))


@pytest.mark.asyncio
async def test_real_skill_check_public_winner_becomes_authoritative_grant(monkeypatch):
    state = make_state()
    engine = make_engine(state)
    engine.config.shield_visibility = "public"
    engine.gm = SimpleNamespace(
        describe_mission_async=lambda *_args: _async_value("mission"),
        announce_mission_result_async=lambda *_args: _async_value("result"),
    )
    engine._parallel_reflection_async = lambda *_args: _async_value(None)
    monkeypatch.setattr(
        "src.traitorsim.core.game_engine_async.MISSION_TYPES", [SkillCheckMission]
    )
    monkeypatch.setattr(
        "src.traitorsim.core.game_engine_async.MISSION_NAMES",
        {SkillCheckMission: "Skill Check"},
    )
    monkeypatch.setattr(
        "src.traitorsim.missions.skill_check.random.uniform",
        Mock(side_effect=[0.7, 0.8, 1.3, 0.9]),
    )

    await engine._run_mission_phase_async()

    assert len(state.shield_grants) == 1
    grant = state.shield_grants[0]
    assert grant.holder_id == "faithful_b"
    assert grant.visibility is ShieldVisibility.PUBLIC
    assert state.public_shield_grants() == [grant.to_dict()]


@pytest.mark.asyncio
async def test_mission_phase_applies_explicit_batch_after_execution(monkeypatch):
    state = make_state()

    class Mission:
        def __init__(self, _state, _config):
            pass

        def execute(self):
            return MissionResult(
                success=True,
                earnings=10,
                shield_grants=[
                    request("faithful_b", visibility=ShieldVisibility.PUBLIC),
                    request("faithful_a"),
                ],
                performance_scores={"faithful_a": 1.0},
            )

    engine = make_engine(state)
    engine.gm = SimpleNamespace(
        describe_mission_async=lambda *_args: _async_value("mission"),
        announce_mission_result_async=lambda *_args: _async_value("result"),
    )
    engine._parallel_reflection_async = lambda *_args: _async_value(None)
    monkeypatch.setattr(
        "src.traitorsim.core.game_engine_async.MISSION_TYPES", [Mission]
    )
    monkeypatch.setattr(
        "src.traitorsim.core.game_engine_async.MISSION_NAMES",
        {Mission: "Shield Mission"},
    )
    await engine._run_mission_phase_async()
    assert [grant.holder_id for grant in state.shield_grants] == [
        "faithful_a",
        "faithful_b",
    ]


async def _async_value(value):
    return value

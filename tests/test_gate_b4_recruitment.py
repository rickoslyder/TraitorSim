"""Focused Gate B4 tests for director-triggered recruitment nights."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    GameState,
    Player,
    RecruitmentDirective,
    RecruitmentMode,
    RecruitmentStatus,
    ShieldGrantRequest,
    ShieldGrantStatus,
    ShieldVisibility,
)
from src.traitorsim.mcp.game_tools import decide_recruitment, get_game_state
from src.traitorsim.mcp.sdk_tools import create_game_tools_for_player


class FakeAgent:
    def __init__(self, player, *, recruitment=None, murder=None, error=None):
        self.player = player
        self.recruitment = recruitment
        self.murder = murder
        self.error = error
        self.tool_context = {}
        self.recruitment_calls = []
        self.murder_calls = []

    async def decide_recruitment_async(self, mode, directive_id, night):
        self.recruitment_calls.append((mode, directive_id, night))
        if self.error:
            raise self.error
        if isinstance(self.recruitment, dict):
            return {
                "directive_id": directive_id,
                "mode": mode,
                **self.recruitment,
            }
        return self.recruitment

    async def choose_murder_victim_async(
        self, allowed_target_ids=None, prior_proposals=None
    ):
        self.murder_calls.append(
            (list(allowed_target_ids or []), list(prior_proposals or []))
        )
        if self.error:
            raise self.error
        if isinstance(self.murder, str):
            self.tool_context["murder_choice"] = {
                "victim": self.murder,
                "reasoning": "bounded murder reason",
            }
        return self.murder


def make_state(*, day=4, traitors=2):
    state = GameState(day=day)
    state.players = [
        Player(id="traitor_a", name="Alex", role=Role.TRAITOR),
        Player(
            id="traitor_b",
            name="Bea",
            role=Role.TRAITOR,
            alive=traitors > 1,
        ),
        Player(id="target", name="Tara", role=Role.FAITHFUL),
        Player(id="faithful_a", name="Ada", role=Role.FAITHFUL),
        Player(id="faithful_b", name="Ben", role=Role.FAITHFUL),
        Player(id="dead", name="Dee", role=Role.FAITHFUL, alive=False),
    ]
    return state


def make_engine(state, *, recruitment=None, murders=None, enabled=True):
    engine = GameEngineAsync(
        GameConfig(
            total_players=len(state.players),
            num_traitors=max(1, len(state.alive_traitors)),
            enable_recruitment=enabled,
            enable_death_list=False,
            enable_event_log=False,
            voice_mode="disabled",
        )
    )
    engine.game_state = state
    murders = murders or {}
    engine.player_agents = {
        player.id: FakeAgent(
            player,
            recruitment=recruitment if player.id == "target" else None,
            murder=murders.get(player.id),
        )
        for player in state.players
    }
    return engine


def shield(state, holder, day=None):
    state.apply_shield_grants(
        [
            ShieldGrantRequest(
                holder_id=holder,
                designated_murder_day=state.day if day is None else day,
                visibility=ShieldVisibility.PRIVATE,
            )
        ],
        awarded_day=state.day,
        maximum_holders=22,
    )


def schedule(engine, mode, *, night=None, target="target"):
    return engine.schedule_recruitment_directive(
        night=engine.game_state.day if night is None else night,
        mode=mode,
        target_player_id=target,
    )


@pytest.mark.asyncio
async def test_no_directive_runs_ordinary_b2a_once_and_never_auto_schedules():
    state = make_state(traitors=1)
    engine = make_engine(state, murders={"traitor_a": "faithful_a"})
    # A prior Traitor banishment and low count are not recruitment triggers.
    state.banished_players.append("Bea")

    await engine._run_turret_phase_async()

    assert len(engine.player_agents["traitor_a"].murder_calls) == 1
    assert state.last_murder_victim == "Ada"
    assert state.recruitment_directives == []
    assert state.recruitment_history == []


def test_scheduling_is_deterministic_future_or_current_and_duplicate_is_atomic():
    state = make_state()
    engine = make_engine(state)
    first = schedule(engine, "standard")
    assert first == RecruitmentDirective(
        directive_id="recruitment-night-004-standard-target",
        night=4,
        mode=RecruitmentMode.STANDARD,
        target_player_id="target",
        status=RecruitmentStatus.PENDING,
        resolution=None,
    )
    future = schedule(engine, RecruitmentMode.STANDARD, night=5)
    assert future.directive_id == "recruitment-night-005-standard-target"
    before = deepcopy(state.to_export_dict())
    with pytest.raises(ValueError, match="already"):
        schedule(engine, "standard")
    assert state.to_export_dict() == before


@pytest.mark.parametrize(
    "mutate,kwargs",
    [
        (lambda _state: None, {"mode": "invented"}),
        (lambda _state: None, {"mode": "standard", "night": "4"}),
        (
            lambda state: setattr(state.get_player("target"), "alive", False),
            {"mode": "standard"},
        ),
        (lambda _state: None, {"mode": "standard", "target": "unknown"}),
        (
            lambda state: setattr(state.get_player("target"), "role", Role.TRAITOR),
            {"mode": "standard"},
        ),
        (
            lambda state: setattr(state.get_player("traitor_a"), "alive", False),
            {"mode": "standard"},
        ),
    ],
)
def test_malformed_or_ineligible_scheduling_fails_atomically(mutate, kwargs):
    state = make_state()
    mutate(state)
    engine = make_engine(state)
    before = deepcopy(state.to_export_dict())
    with pytest.raises(ValueError):
        schedule(engine, kwargs.pop("mode"), **kwargs)
    assert state.to_export_dict() == before


def test_disabled_and_mode_cardinality_validation_fail_closed():
    with pytest.raises(ValueError, match="disabled"):
        schedule(make_engine(make_state(), enabled=False), "standard")
    with pytest.raises(ValueError, match="more than one"):
        schedule(make_engine(make_state(traitors=1)), "standard")
    with pytest.raises(ValueError, match="exactly one"):
        schedule(make_engine(make_state()), "sole_traitor_ultimatum")
    assert (
        schedule(make_engine(make_state(traitors=1)), "sole_traitor_ultimatum").mode
        is RecruitmentMode.SOLE_TRAITOR_ULTIMATUM
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutate",
    [
        lambda engine, directive: setattr(directive, "mode", "invented"),
        lambda engine, directive: setattr(directive, "directive_id", "malformed"),
        lambda engine, directive: setattr(directive, "target_player_id", "unknown"),
        lambda engine, directive: setattr(
            engine.game_state.get_player("target"), "role", Role.TRAITOR
        ),
        lambda engine, directive: setattr(engine.config, "enable_recruitment", False),
    ],
)
async def test_invalid_runtime_directive_is_rejected_without_ordinary_murder(mutate):
    state = make_state()
    engine = make_engine(state, recruitment={"decision": True, "reasoning": "yes"})
    directive = schedule(engine, "standard")
    mutate(engine, directive)

    with pytest.raises(ValueError):
        await engine._run_turret_phase_async()

    assert directive.status is RecruitmentStatus.REJECTED
    assert state.recruitment_history == []
    assert state.murder_decision_history == []
    assert state.murdered_players == []
    assert all(not agent.tool_context for agent in engine.player_agents.values())


@pytest.mark.asyncio
async def test_stale_runtime_directive_rejects_without_partial_resolution():
    state = make_state()
    engine = make_engine(state, recruitment={"decision": True, "reasoning": "yes"})
    directive = schedule(engine, "standard")
    state.get_player("target").alive = False
    before_roles = [
        (player.id, player.role, player.was_recruited) for player in state.players
    ]

    with pytest.raises(ValueError, match="target"):
        await engine._run_turret_phase_async()

    assert [
        (player.id, player.role, player.was_recruited) for player in state.players
    ] == before_roles
    assert directive.status is RecruitmentStatus.REJECTED
    assert state.recruitment_history == []
    assert state.murder_decision_history == []
    assert all(not agent.tool_context for agent in engine.player_agents.values())


def active_offer_context(state, caller="target"):
    state.phase = GamePhase.TURRET
    player = state.get_player(caller)
    return {
        "player_id": caller,
        "player": player,
        "game_state": state,
        "active_recruitment_offer": {
            "directive_id": "recruitment-night-004-standard-target",
            "night": 4,
            "mode": "standard",
            "target_player_id": "target",
        },
    }


@pytest.mark.parametrize(
    "change,args",
    [
        (
            lambda state, context: setattr(state, "phase", GamePhase.SOCIAL),
            {"decision": True, "reasoning": "yes"},
        ),
        (
            lambda _state, context: context.update(
                player_id="faithful_a", player=_state.get_player("faithful_a")
            ),
            {"decision": True, "reasoning": "yes"},
        ),
        (
            lambda _state, context: context["active_recruitment_offer"].update(
                target_player_id="faithful_a"
            ),
            {"decision": True, "reasoning": "yes"},
        ),
        (
            lambda _state, _context: None,
            {
                "directive_id": "wrong",
                "mode": "standard",
                "decision": True,
                "reasoning": "yes",
            },
        ),
        (
            lambda _state, _context: None,
            {
                "directive_id": "recruitment-night-004-standard-target",
                "mode": "sole_traitor_ultimatum",
                "decision": True,
                "reasoning": "yes",
            },
        ),
        (
            lambda state, _context: setattr(
                state.get_player("target"), "role", Role.TRAITOR
            ),
            {"decision": True, "reasoning": "yes"},
        ),
        (
            lambda state, _context: setattr(state.get_player("target"), "alive", False),
            {"decision": True, "reasoning": "yes"},
        ),
        (lambda _state, _context: None, {"decision": "true", "reasoning": "yes"}),
        (lambda _state, _context: None, {"decision": True, "reasoning": ""}),
        (lambda _state, _context: None, {"decision": True, "reasoning": "x" * 501}),
        (
            lambda _state, context: context.pop("active_recruitment_offer"),
            {"decision": True, "reasoning": "yes"},
        ),
    ],
)
def test_decision_mcp_rejects_every_wrong_boundary(change, args):
    state = make_state()
    context = active_offer_context(state)
    change(state, context)
    complete = {
        "directive_id": "recruitment-night-004-standard-target",
        "mode": "standard",
        **args,
    }
    result = decide_recruitment(complete, context)
    assert result["isError"] is True
    assert "recruitment_decision_result" not in context


def test_decision_mcp_records_only_target_scoped_ephemeral_result_and_is_registered():
    state = make_state()
    context = active_offer_context(state)
    result = decide_recruitment(
        {
            "directive_id": "recruitment-night-004-standard-target",
            "mode": "standard",
            "decision": True,
            "reasoning": "I choose this private path.",
        },
        context,
    )
    assert "isError" not in result
    assert context["recruitment_decision_result"] == {
        "directive_id": "recruitment-night-004-standard-target",
        "mode": "standard",
        "decision": True,
        "reasoning": "I choose this private path.",
    }
    assert "decide_recruitment" in [
        tool.name for tool in create_game_tools_for_player(context)
    ]


@pytest.mark.asyncio
async def test_standard_accept_converts_once_refreshes_knowledge_replaces_murder_and_shields():
    state = make_state()
    shield(state, "faithful_a")
    shield(state, "faithful_b", day=5)
    engine = make_engine(
        state,
        recruitment={"decision": True, "reasoning": "private acceptance"},
        murders={"traitor_a": "faithful_a", "traitor_b": "faithful_a"},
    )
    schedule(engine, "standard")

    await engine._run_turret_phase_async()

    target = state.get_player("target")
    assert target.role is Role.TRAITOR and target.was_recruited
    assert state.recruited_players == ["Tara"]
    assert state.private_knowledge_for("target")["living_traitor_teammates"] == [
        {"id": "traitor_a", "name": "Alex"},
        {"id": "traitor_b", "name": "Bea"},
    ]
    assert {
        item["id"]
        for item in state.private_knowledge_for("traitor_a")["living_traitor_teammates"]
    } == {"target", "traitor_b"}
    faithful_view = get_game_state({}, {"game_state": state, "player_id": "faithful_a"})
    assert (
        "target"
        not in json.loads(faithful_view["content"][0]["text"])["private_knowledge"]
    )
    assert state.private_knowledge_for("unknown") == {}
    assert state.last_murder_victim is None and state.murder_decision_history == []
    assert all(not agent.murder_calls for agent in engine.player_agents.values())
    assert (
        state.shield_grants[0].resolution_reason
        == "recruitment_replaced_ordinary_murder"
    )
    assert state.shield_grants[1].status is ShieldGrantStatus.PENDING
    history = state.recruitment_history[0]
    assert history["prior_role"] == "faithful" and history["final_role"] == "traitor"
    assert history["decision"] is True and history["reasoning"] == "private acceptance"
    assert history["night_path"] == "standard_recruitment_no_murder"
    json.dumps(state.to_export_dict())


@pytest.mark.asyncio
async def test_standard_decline_replaces_murder_and_is_public_safe():
    state = make_state()
    shield(state, "target")
    engine = make_engine(
        state, recruitment={"decision": False, "reasoning": "secret no"}
    )
    schedule(engine, "standard")
    public_logs = []
    engine.logger = SimpleNamespace(
        info=lambda value: public_logs.append(str(value)),
        warning=lambda value: public_logs.append(str(value)),
        error=lambda value: public_logs.append(str(value)),
    )

    await engine._run_turret_phase_async()

    assert state.get_player("target").role is Role.FAITHFUL
    assert state.last_murder_victim is None and state.murdered_players == []
    assert state.shield_grants[0].status is ShieldGrantStatus.EXPIRED
    public = json.dumps(state.events) + "\n" + "\n".join(public_logs)
    assert all(event["target"] is None for event in state.events)
    for private in (
        "Tara",
        "faithful",
        "traitor",
        "secret no",
        "provider",
        "prompt",
    ):
        assert private.lower() not in public.lower()
    assert state.recruitment_history[0]["decision"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad", [None, {}, {"decision": "yes"}, RuntimeError("provider secret")]
)
@pytest.mark.parametrize(
    "mode,traitors,expected",
    [("standard", 2, False), ("sole_traitor_ultimatum", 1, True)],
)
async def test_missing_error_or_malformed_decision_uses_deterministic_role_neutral_fallback(
    bad, mode, traitors, expected
):
    state = make_state(traitors=traitors)
    engine = make_engine(state, recruitment=bad)
    if isinstance(bad, BaseException):
        engine.player_agents["target"].error = bad
    schedule(engine, mode)
    await engine._run_turret_phase_async()
    history = state.recruitment_history[0]
    assert history["decision"] is expected
    assert history["decision_status"] == "technical_fallback"
    assert "provider" not in json.dumps(state.events).lower()
    assert all(not agent.tool_context for agent in engine.player_agents.values())


@pytest.mark.asyncio
async def test_ultimatum_accept_converts_before_shared_b2a_and_reuses_shield_resolution():
    state = make_state(traitors=1)
    shield(state, "faithful_a")
    engine = make_engine(
        state,
        recruitment={"decision": True, "reasoning": "join"},
        murders={"traitor_a": "faithful_a", "target": "faithful_a"},
    )
    schedule(engine, "sole_traitor_ultimatum")

    await engine._run_turret_phase_async()

    decision = state.murder_decision_history[-1]
    assert decision["living_traitor_proposer_ids"] == ["target", "traitor_a"]
    assert decision["eligible_target_ids"] == ["faithful_a", "faithful_b"]
    assert all(
        "target" not in call[0]
        for call in engine.player_agents["traitor_a"].murder_calls
    )
    assert len(engine.player_agents["traitor_a"].murder_calls) == 1
    assert len(engine.player_agents["target"].murder_calls) == 1
    assert state.get_player("faithful_a").alive
    assert state.last_murder_victim is None
    assert state.shield_grants[0].status is ShieldGrantStatus.CONSUMED
    assert state.recruitment_history[0]["murder_resolution"] == decision


@pytest.mark.asyncio
async def test_ultimatum_decline_unshielded_murders_only_target():
    state = make_state(traitors=1)
    engine = make_engine(
        state,
        recruitment={"decision": False, "reasoning": "decline"},
        murders={"traitor_a": "faithful_a"},
    )
    schedule(engine, "sole_traitor_ultimatum")
    emitted = []
    engine._emit_event = lambda event_type, payload=None: emitted.append(
        (event_type, payload)
    )

    await engine._run_turret_phase_async()

    assert not state.get_player("target").alive
    assert state.get_player("target").role is Role.FAITHFUL
    assert state.murdered_players == ["Tara"] and state.last_murder_victim == "Tara"
    assert state.murder_decision_history == []
    assert not engine.player_agents["traitor_a"].murder_calls
    assert len(emitted) == 1  # Turret phase change only; reveal waits for Breakfast.
    assert emitted[0][0].name == "PHASE_CHANGED"
    assert state.pending_murder_reveal_player_id == "target"


@pytest.mark.asyncio
async def test_ultimatum_decline_shielded_survives_and_only_current_grants_resolve():
    state = make_state(traitors=1)
    shield(state, "target")
    shield(state, "faithful_a")
    shield(state, "faithful_b", day=5)
    engine = make_engine(state, recruitment={"decision": False, "reasoning": "decline"})
    schedule(engine, "sole_traitor_ultimatum")

    await engine._run_turret_phase_async()

    assert state.get_player("target").alive
    assert state.get_player("target").role is Role.FAITHFUL
    assert state.last_murder_victim is None and state.murdered_players == []
    grants = {grant.holder_id: grant for grant in state.shield_grants}
    assert grants["target"].status is ShieldGrantStatus.CONSUMED
    assert grants["faithful_a"].status is ShieldGrantStatus.EXPIRED
    assert grants["faithful_b"].status is ShieldGrantStatus.PENDING
    history = state.recruitment_history[0]
    assert history["night_path"] == "ultimatum_decline_shield_protected"
    assert history["shield_resolution"]


@pytest.mark.asyncio
async def test_history_export_complete_idempotent_and_public_projection_omits_private_offer():
    state = make_state()
    engine = make_engine(
        state, recruitment={"decision": True, "reasoning": "private why"}
    )
    directive = schedule(engine, "standard")
    await engine._run_turret_phase_async()

    # Re-resolving is forbidden and cannot duplicate compatibility history.
    with pytest.raises(ValueError):
        await engine._resolve_recruitment_directive_async(directive)
    assert state.recruited_players == ["Tara"]
    assert len(state.recruitment_history) == 1
    exported = state.to_export_dict()
    json.dumps(exported)
    assert (
        exported["recruitment_history"][0]["directive"]["directive_id"]
        == directive.directive_id
    )
    public = json.loads(
        get_game_state({}, {"game_state": state, "player_id": "faithful_a"})["content"][
            0
        ]["text"]
    )
    public_text = json.dumps(public)
    assert "recruitment_history" not in public
    assert "private why" not in public_text
    assert directive.directive_id not in public_text


@pytest.mark.asyncio
async def test_player_sdk_clears_all_recruitment_context_on_success_fallback_and_exception(
    monkeypatch,
):
    state = make_state()
    agent = PlayerAgentSDK(state.get_player("target"), state)

    async def success(_prompt):
        agent.tool_context["recruitment_decision_result"] = {
            "directive_id": "d",
            "mode": "standard",
            "decision": True,
            "reasoning": "yes",
        }

    for implementation in (success, lambda _prompt: _async_value(None), _raise_async):
        monkeypatch.setattr(agent, "_query_with_fallback", implementation)
        result = await agent.decide_recruitment_async("standard", "d", 4)
        assert result is not None
        if implementation is success:
            assert result["decision"] is True
        else:
            assert result["decision"] is False
            assert result["decision_status"] == "technical_fallback"
        assert not any("recruit" in key for key in agent.tool_context)


async def _async_value(value):
    return value


async def _raise_async(_prompt):
    raise RuntimeError("technical private failure")

"""f2-agents: the pardon and constrained murders reach real player backends.

Offline only: PlayerAgentSDK's model query is monkeypatched and Concordia uses
a fake entity, so no provider is called.
"""

from __future__ import annotations

import asyncio

import pytest

from src.traitorsim.agents.concordia_player_backend import ConcordiaPlayerBackend
from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase
from src.traitorsim.mcp import game_tools
from src.traitorsim.mcp.sdk_tools import create_game_tools_for_player
from tests.test_concordia_player_backend import (
    FakeConcordiaEntity,
    _backend_with_fake,
)
from tests.test_us_s5_accomplice_and_pardon_p4f import _nb_engine, _roundtable

HOLDER = "p05"
CANDIDATE = "p00"


def _sdk_engine(day=6):
    """New Blood engine whose pardon holder is a real PlayerAgentSDK."""
    engine = _nb_engine(day=day)
    state = engine.game_state
    engine.player_agents[HOLDER] = PlayerAgentSDK(
        state.get_player(HOLDER), state, config=engine.config
    )
    engine.grant_pardon(holder_id=HOLDER, day=day)
    return engine


def _pardon_args(**overrides):
    args = {
        "day": 6,
        "banished_player_id": CANDIDATE,
        "decision": True,
        "reasoning": "Keep them for now.",
    }
    args.update(overrides)
    return args


def _live_offer_context(engine, player_id=HOLDER):
    """The context the engine builds while it waits on the holder."""
    state = engine.game_state
    state.phase = GamePhase.ROUNDTABLE
    state.pardon_record["banished_candidate_id"] = CANDIDATE
    return {
        "player_id": player_id,
        "player": state.get_player(player_id),
        "game_state": state,
        "active_pardon_offer": {"day": state.day, "banished_player_id": CANDIDATE},
    }


# --- Finding 3: the pardon on real player agents --------------------------------


@pytest.mark.asyncio
async def test_player_agent_sdk_pardon_through_the_mcp_tool_undoes_the_banishment(
    monkeypatch,
) -> None:
    engine = _sdk_engine()
    agent = engine.player_agents[HOLDER]
    prompts = []

    async def fake_query(prompt):
        prompts.append(prompt)
        tools = {t.name: t for t in create_game_tools_for_player(agent.tool_context)}
        result = await tools["decide_pardon"].handler(_pardon_args())
        assert "isError" not in result

    monkeypatch.setattr(agent, "_query_with_fallback", fake_query)
    await _roundtable(engine, monkeypatch, CANDIDATE)

    state = engine.game_state
    assert state.get_player(CANDIDATE).alive
    assert state.pardon_record["status"] == "used"
    assert state.pardon_record["decision_status"] == "submitted"
    assert len(prompts) == 1 and "decide_pardon" in prompts[0]
    assert not any("pardon" in key for key in agent.tool_context)


@pytest.mark.parametrize("mode", ["decline", "silent", "raises"])
@pytest.mark.asyncio
async def test_player_agent_sdk_declined_or_silent_pardon_lets_the_banishment_stand(
    monkeypatch, mode
) -> None:
    engine = _sdk_engine()
    agent = engine.player_agents[HOLDER]

    async def fake_query(_prompt):
        if mode == "raises":
            raise RuntimeError("provider down")
        if mode == "decline":
            game_tools.decide_pardon(_pardon_args(decision=False), agent.tool_context)

    monkeypatch.setattr(agent, "_query_with_fallback", fake_query)
    await _roundtable(engine, monkeypatch, CANDIDATE)

    state = engine.game_state
    assert not state.get_player(CANDIDATE).alive
    assert state.pardon_record["status"] == "declined"
    expected = "submitted" if mode == "decline" else "technical_fallback_banishment_stands"
    assert state.pardon_record["decision_status"] == expected
    assert not any("pardon" in key for key in agent.tool_context)


@pytest.mark.asyncio
async def test_player_agent_sdk_pardon_without_an_engine_offer_does_not_query(
    monkeypatch,
) -> None:
    engine = _sdk_engine()
    agent = engine.player_agents[HOLDER]
    calls = []
    monkeypatch.setattr(agent, "_query_with_fallback", lambda p: calls.append(p))
    assert await agent.decide_pardon_async(day=6, banished_player_id=CANDIDATE) is None
    assert calls == []


def test_decide_pardon_tool_is_registered_and_allowed() -> None:
    engine = _sdk_engine()
    agent = engine.player_agents[HOLDER]
    assert "decide_pardon" in [t.name for t in create_game_tools_for_player(agent.tool_context)]
    assert "decide_pardon" in game_tools.TOOL_DEFINITIONS
    assert "mcp__game__decide_pardon" in agent._build_options().allowed_tools


def test_decide_pardon_tool_records_one_valid_decision() -> None:
    engine = _sdk_engine()
    context = _live_offer_context(engine)
    result = game_tools.decide_pardon(_pardon_args(), context)
    assert "isError" not in result
    assert context["pardon_decision_result"] == {
        "day": 6,
        "banished_player_id": CANDIDATE,
        "decision": True,
        "reasoning": "Keep them for now.",
    }
    # Single use: a second call is rejected and poisons the advisory.
    again = game_tools.decide_pardon(_pardon_args(decision=False), context)
    assert again["isError"] is True
    assert "pardon_decision_result" not in context
    assert context["pardon_action_invalid"] is True
    # Tool calls never mutate the authoritative record.
    assert engine.game_state.pardon_record["status"] == "granted"


@pytest.mark.parametrize(
    "case",
    [
        "no_offer",
        "wrong_day",
        "wrong_candidate",
        "not_holder",
        "record_spent",
        "wrong_phase",
        "non_bool",
        "empty_reasoning",
        "long_reasoning",
        "offer_record_mismatch",
    ],
)
def test_decide_pardon_tool_rejects_anything_off_the_authoritative_offer(case) -> None:
    engine = _sdk_engine()
    state = engine.game_state
    context = _live_offer_context(engine)
    args = _pardon_args()
    if case == "no_offer":
        context.pop("active_pardon_offer")
    elif case == "wrong_day":
        args["day"] = 5
    elif case == "wrong_candidate":
        args["banished_player_id"] = "p07"
    elif case == "not_holder":
        context = _live_offer_context(engine, player_id="p03")
    elif case == "record_spent":
        state.pardon_record["status"] = "declined"
    elif case == "wrong_phase":
        state.phase = GamePhase.TURRET
    elif case == "non_bool":
        args["decision"] = "yes"
    elif case == "empty_reasoning":
        args["reasoning"] = "  "
    elif case == "long_reasoning":
        args["reasoning"] = "x" * 501
    elif case == "offer_record_mismatch":
        state.pardon_record["banished_candidate_id"] = "p07"
    result = game_tools.decide_pardon(args, context)
    assert result["isError"] is True
    assert "pardon_decision_result" not in context


@pytest.mark.parametrize("choice, used", [("pardon", True), ("let_stand", False)])
@pytest.mark.asyncio
async def test_concordia_backend_answers_the_pardon_offer(monkeypatch, choice, used) -> None:
    engine = _nb_engine(day=6)
    state = engine.game_state
    entity = FakeConcordiaEntity(name="P05")
    entity.next_action = choice
    engine.player_agents[HOLDER] = ConcordiaPlayerBackend(
        player=state.get_player(HOLDER),
        game_state=state,
        config=GameConfig(agent_backend="concordia"),
        entity=entity,
    )
    engine.grant_pardon(holder_id=HOLDER, day=6)
    await _roundtable(engine, monkeypatch, CANDIDATE)
    assert set(entity.action_specs[-1].options) == {"pardon", "let_stand"}
    assert state.get_player(CANDIDATE).alive is used
    assert state.pardon_record["status"] == ("used" if used else "declined")
    assert state.pardon_record["decision_status"] == "submitted"


# --- Finding 10: Concordia murder signature ----------------------------------------


def test_concordia_murder_accepts_engine_kwargs_and_obeys_the_allowed_set() -> None:
    entity = FakeConcordiaEntity(name="Alice")
    entity.next_action = "player_03"
    backend = _backend_with_fake(entity, observer_index=0)
    victim = asyncio.run(
        backend.choose_murder_victim_async(
            allowed_target_ids=["player_03"],
            prior_proposals=[{"proposer_id": "player_01", "target_id": "player_03"}],
        )
    )
    assert victim == "player_03"
    assert list(entity.action_specs[-1].options) == ["player_03"]
    assert "allowed_murder_target_ids" not in backend.tool_context
    assert "prior_murder_proposals" not in backend.tool_context


def test_concordia_murder_outside_the_allowed_set_fails_closed() -> None:
    entity = FakeConcordiaEntity(name="Alice")
    entity.next_action = "player_02"  # a living Faithful, but not allowed tonight
    backend = _backend_with_fake(entity, observer_index=0)
    assert (
        asyncio.run(
            backend.choose_murder_victim_async(allowed_target_ids=["player_03"], prior_proposals=[])
        )
        is None
    )
    assert all(p.alive for p in backend.game_state.players)


def test_concordia_murder_with_an_empty_allowed_set_offers_nothing() -> None:
    entity = FakeConcordiaEntity(name="Alice")
    backend = _backend_with_fake(entity, observer_index=0)
    assert asyncio.run(backend.choose_murder_victim_async(allowed_target_ids=[])) is None
    assert entity.action_specs == []

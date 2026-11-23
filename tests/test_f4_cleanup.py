"""Fix packet f4-cleanup: second-review findings on 9c1cc5f..cfbe39d.

Each test reproduces one finding. All deterministic and scripted; no provider
is ever called (Concordia uses a fake entity, PlayerAgentSDK is never queried).
"""

from __future__ import annotations

import asyncio

import pytest

from src.traitorsim.agents.concordia_player_backend import legal_murder_targets
from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_state import FinaleStatus
from src.traitorsim.events import EventBus
from src.traitorsim.mcp import game_tools
from src.traitorsim.mcp.game_tools import choose_murder_victim

from tests.test_concordia_player_backend import FakeConcordiaEntity, _backend_with_fake
from tests.test_f2_agents_pardon_and_concordia_murder import (
    _live_offer_context,
    _pardon_args,
    _sdk_engine,
)
from tests.test_finale_entry_and_charity_p4a import _stub_roundtable
from tests.test_ie_s2_runnable_p4b import _engine, _state
from tests.test_uk_s4_secret_traitor_p4d import SECRET, _uk4_engine


def _kill(state, *ids):
    for pid in ids:
        state.get_player(pid).alive = False


# --- finding 1: Secret Traitor power across the finale ------------------------


@pytest.mark.asyncio
async def test_round_table_banishing_the_last_regular_ends_her_power(monkeypatch) -> None:
    """Fire entered straight from the Round Table: no Turret re-evaluates her."""
    engine = _uk4_engine(count=10)  # entry_count 4; power end never scheduled
    state = engine.game_state
    _kill(state, "p01", "p02", "p07", "p08", "p09")
    assert [p.id for p in state.alive_players] == ["p00", SECRET, "p04", "p05", "p06"]
    state.phase = GamePhase.ROUNDTABLE
    _stub_roundtable(engine, monkeypatch, banish_id="p00")
    await engine._run_roundtable_phase_async()

    assert state.no_murder_final_transition.active is True  # no Turret will run
    assert state.secret_traitor_active is False
    assert state.secret_traitor_record["end_reason"] == "no_living_regular_traitor"
    assert state.secret_traitor_record["power_ended_day"] == state.day


@pytest.mark.asyncio
async def test_fire_banishing_the_last_regular_ends_her_power() -> None:
    engine = _uk4_engine(count=10)
    state = engine.game_state
    _kill(state, "p01", "p02", "p05", "p06", "p07", "p08")
    state.phase = GamePhase.ROUNDTABLE
    assert engine._enter_finale_at_entry_count(reason="test_entry") is True
    engine._apply_finale_banishment("p00")
    assert state.secret_traitor_active is False
    assert state.secret_traitor_record["end_reason"] == "no_living_regular_traitor"


@pytest.mark.asyncio
async def test_finale_ended_record_no_longer_conceals_her(tmp_path) -> None:
    engine = _uk4_engine(count=10)  # a regular survives to the end
    state = engine.game_state
    _kill(state, "p01", "p02", "p05", "p06", "p07", "p08")
    engine.event_bus = EventBus(session_id="f4_finale_ended", base_dir=tmp_path)
    engine._emit_session_started()
    state.phase = GamePhase.ROUNDTABLE
    assert engine._enter_finale_at_entry_count(reason="test_entry") is True
    assert state.concealed_traitor_ids == [SECRET]  # still hidden during the fire
    assert await engine._run_final_firepit_async() is Role.TRAITOR
    assert state.finale.status is FinaleStatus.ENDED

    assert state.secret_traitor_active is False
    assert state.secret_traitor_record["end_reason"] == "game_ended"
    finale_ended = [r for r in engine.event_bus.read_canonical() if r["type"] == "finale_ended"]
    assert len(finale_ended) == 1
    assert "concealed_traitor_ids" not in finale_ended[0]["knowledge"]
    # Every earlier record during the fire still concealed her.
    earlier = [r for r in engine.event_bus.read_canonical() if r["type"] != "finale_ended"]
    assert earlier and all(
        r["knowledge"].get("concealed_traitor_ids") == [SECRET] for r in earlier
    )


# --- finding 2: unmet recruit guards outside private_knowledge_for -----------


def _unmet_recruit_state():
    engine = _engine(_state(count=8, traitors=3), ruleset_id="ie_s2")
    state = engine.game_state
    recruit = state.get_player("p03")
    recruit.role = Role.TRAITOR
    state.unmet_recruit_ids = ["p03"]
    return state, recruit


def test_unmet_recruit_sees_no_teammates_through_any_accessor() -> None:
    state, recruit = _unmet_recruit_state()
    assert state.visible_traitor_teammates_for(recruit) == []
    # The originals still know her.
    assert "p03" in [p.id for p in state.visible_traitor_teammates_for(state.get_player("p00"))]


def test_unmet_recruit_unconstrained_murder_query_is_refused() -> None:
    state, recruit = _unmet_recruit_state()
    texts = {}
    for probe in ("p00", "p04"):  # an original Traitor and a Faithful
        context = {"player": recruit, "player_id": "p03", "game_state": state}
        result = choose_murder_victim({"victim_player_id": probe, "reasoning": "x"}, context)
        assert result["isError"] is True
        assert "murder_choice" not in context
        texts[probe] = result["content"][0]["text"].replace(probe, "<id>")
    assert texts["p00"] == texts["p04"]
    for pid in ("p00", "p01", "p02", "p05"):
        assert pid not in texts["p04"]
    assert legal_murder_targets(state, recruit) == []
    # An allowed set (the engine's shortlist) still works.
    assert legal_murder_targets(state, recruit, {"p05", "p06"}) == ["p05", "p06"]


# --- finding 3: Concordia murder renders earlier proposals ------------------


def test_concordia_murder_prompt_shows_earlier_proposal_targets_only() -> None:
    entity = FakeConcordiaEntity(name="Alice")
    entity.next_action = "player_03"
    backend = _backend_with_fake(entity, observer_index=0)
    victim = asyncio.run(
        backend.choose_murder_victim_async(
            allowed_target_ids=["player_02", "player_03"],
            prior_proposals=[
                {
                    "proposer_id": "player_01",
                    "target_id": "player_03",
                    "reasoning": "secret private reasoning",
                    "status": "valid",
                }
            ],
        )
    )
    assert victim == "player_03"
    prompt = entity.action_specs[-1].call_to_action
    assert "player_03" in prompt and "Earlier team proposals" in prompt
    assert "secret private reasoning" not in prompt
    assert "player_01" not in prompt  # no proposer identity

    entity.action_specs.clear()
    asyncio.run(backend.choose_murder_victim_async(allowed_target_ids=["player_03"]))
    assert "Earlier team proposals" not in entity.action_specs[-1].call_to_action


# --- finding 4: decide_pardon rejects a bool day --------------------------------


def test_decide_pardon_rejects_bool_day_equal_to_one() -> None:
    engine = _sdk_engine(day=1)
    context = _live_offer_context(engine)
    assert context["active_pardon_offer"]["day"] == 1
    result = game_tools.decide_pardon(_pardon_args(day=True), context)
    assert result["isError"] is True
    assert "pardon_decision_result" not in context
    ok_context = _live_offer_context(engine)
    assert "isError" not in game_tools.decide_pardon(_pardon_args(day=1), ok_context)


# --- finding 5: dead emergency murder fallback --------------------------------


def test_player_agent_sdk_has_no_unguarded_emergency_murder_fallback() -> None:
    assert not hasattr(PlayerAgentSDK, "_emergency_fallback_murder")

"""Shield disclosure: keep secret / tell a few / announce, with tracked knowers."""

from __future__ import annotations

import pytest

from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_state import (
    GameState,
    Player,
    ShieldGrantRequest,
    ShieldVisibility,
    TrustMatrix,
    apply_shield_disclosure,
)
from src.traitorsim.mcp import game_tools


def _state():
    state = GameState(day=2, phase=GamePhase.MISSION)
    state.players = [
        Player("p01", "Ada", Role.TRAITOR),
        Player("p02", "Ben", Role.FAITHFUL),
        Player("p03", "Cy", Role.FAITHFUL),
        Player("p04", "Di", Role.FAITHFUL, alive=False),
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    [grant] = state.apply_shield_grants(
        [ShieldGrantRequest("p02", 2, ShieldVisibility.PRIVATE)],
        awarded_day=2,
        maximum_holders=1,
        enabled=True,
    )
    return state, grant


def _sees(state, viewer):
    return [g["holder_id"] for g in state.private_knowledge_for(viewer).get("shield_grants", [])]


def test_secret_shield_visible_only_to_holder():
    state, grant = _state()
    apply_shield_disclosure(state, grant.grant_id, "keep_secret", [])
    assert _sees(state, "p02") == ["p02"]
    assert _sees(state, "p01") == [] and _sees(state, "p03") == []


def test_tell_reaches_traitor_who_was_told_only():
    state, grant = _state()
    audit = apply_shield_disclosure(state, grant.grant_id, "tell", ["p01"])
    assert audit["told_ids"] == ["p01"]
    assert _sees(state, "p01") == ["p02"]
    assert _sees(state, "p03") == []
    assert grant.visibility is ShieldVisibility.PRIVATE


def test_announce_makes_shield_public():
    state, grant = _state()
    apply_shield_disclosure(state, grant.grant_id, "announce", [])
    assert grant.visibility is ShieldVisibility.PUBLIC
    assert _sees(state, "p03") == ["p02"]
    with pytest.raises(ValueError):
        apply_shield_disclosure(state, grant.grant_id, "tell", ["p03"])


@pytest.mark.parametrize("told", [["p04"], ["p02"], ["p99"]])
def test_tell_rejects_dead_self_unknown(told):
    state, grant = _state()
    with pytest.raises(ValueError):
        apply_shield_disclosure(state, grant.grant_id, "tell", told)


def _ctx(state, grant, pid="p02"):
    return {
        "player": state.get_player(pid),
        "player_id": pid,
        "game_state": state,
        "active_shield_offer": {"grant_id": grant.grant_id},
    }


def _args(grant, **kw):
    base = {"grant_id": grant.grant_id, "mode": "tell", "told_player_ids": ["p03"], "reasoning": "Cy has been straight with me."}
    base.update(kw)
    return base


def test_tool_records_single_valid_answer():
    state, grant = _state()
    ctx = _ctx(state, grant)
    result = game_tools.decide_shield_disclosure(_args(grant), ctx)
    assert not result.get("isError")
    assert ctx["shield_disclosure_result"]["told_player_ids"] == ["p03"]
    again = game_tools.decide_shield_disclosure(_args(grant), ctx)
    assert again.get("isError") and ctx.get("shield_disclosure_invalid")
    assert "shield_disclosure_result" not in ctx


@pytest.mark.parametrize(
    "kw",
    [
        {"mode": "shout"},
        {"told_player_ids": []},
        {"told_player_ids": ["p04"]},
        {"told_player_ids": ["p01", "p01"]},
        {"mode": "announce", "told_player_ids": ["p03"]},
        {"reasoning": " "},
        {"grant_id": "other"},
    ],
)
def test_tool_rejects_and_poisons(kw):
    state, grant = _state()
    ctx = _ctx(state, grant)
    assert game_tools.decide_shield_disclosure(_args(grant, **kw), ctx).get("isError")
    assert ctx.get("shield_disclosure_invalid") is True


def test_non_holder_cannot_decide():
    state, grant = _state()
    ctx = _ctx(state, grant, pid="p01")
    assert game_tools.decide_shield_disclosure(_args(grant), ctx).get("isError")

"""Fix packet f1-leaks: Secret Traitor hidden-information leaks.

Each test reproduces one finding from the independent review of
9c1cc5f..f47ab7f. All deterministic and scripted; no provider is ever called.
"""

from __future__ import annotations

import pytest

from src.traitorsim.agents.concordia_player_backend import legal_murder_targets
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_state import FinaleStatus
from src.traitorsim.core.rulesets import RulesetError, validate_ruleset
from src.traitorsim.events import EventBus
from src.traitorsim.events.replay import capture_knowledge_snapshot, project_knowledge
from src.traitorsim.mcp.game_tools import choose_murder_victim

from tests.test_uk_s4_secret_traitor_p4d import SECRET, _raw_profile, _uk4_engine

REGULARS = ["p00", "p01", "p02"]


def _tool_text(result) -> str:
    return result["content"][0]["text"]


# --- finding 1: audience projection -------------------------------------------


def test_audience_cannot_single_out_the_active_secret_traitor() -> None:
    engine = _uk4_engine(count=22)
    state = engine.game_state
    state.players[10].alive = False  # a dead Faithful keeps its audience role
    snapshot = capture_knowledge_snapshot(state)
    assert snapshot["concealed_traitor_ids"] == [SECRET]

    audience = project_knowledge(snapshot, mode="audience", viewer_id="p04")
    roles = {i["id"]: i["role_visible"] for i in audience["roster"]}
    living_faithful = [p.id for p in state.alive_players if p.role is Role.FAITHFUL]
    assert roles[SECRET] is None
    for pid in living_faithful:
        assert roles[pid] is None, pid
    # She is indistinguishable from every living Faithful.
    unlabelled = sorted(pid for pid, role in roles.items() if role is None)
    assert unlabelled == sorted(living_faithful + [SECRET])
    for pid in REGULARS:
        assert roles[pid] == "traitor"
    assert roles["p10"] == "faithful"
    assert audience["living_traitor_team"] == REGULARS


def test_audience_sees_every_role_again_once_her_power_ends() -> None:
    engine = _uk4_engine(count=22)
    engine.game_state.secret_traitor_active = False
    snapshot = capture_knowledge_snapshot(engine.game_state)
    audience = project_knowledge(snapshot, mode="audience", viewer_id="p04")
    roles = {i["id"]: i["role_visible"] for i in audience["roster"]}
    assert None not in roles.values()
    assert roles[SECRET] == "traitor"


# --- finding 2: murder tool error text ------------------------------------------


@pytest.mark.parametrize("probe", [SECRET, "p01", "ghost", "p05"])
def test_murder_tool_errors_echo_only_the_allowed_set(probe) -> None:
    engine = _uk4_engine(count=10)
    state = engine.game_state
    shortlist = ["p06", "p07", "p08"]
    context = {
        "player": state.get_player("p00"),
        "player_id": "p00",
        "game_state": state,
        "allowed_murder_target_ids": set(shortlist),
    }
    result = choose_murder_victim({"victim_player_id": probe, "reasoning": "x"}, context)
    assert result["isError"] is True
    text = _tool_text(result)
    assert str(shortlist) in text
    # The off-list Faithful p05/p09 never appears; nor does the alive-Faithful list.
    for pid in ("p04", "p05", "p09"):
        if pid != probe:
            assert pid not in text
    assert "murder_choice" not in context


def test_murder_tool_without_allowed_set_fails_closed_while_she_is_concealed() -> None:
    engine = _uk4_engine(count=10)
    state = engine.game_state
    texts = {}
    for probe in (SECRET, "p04"):
        context = {"player": state.get_player("p00"), "player_id": "p00", "game_state": state}
        result = choose_murder_victim({"victim_player_id": probe, "reasoning": "x"}, context)
        assert result["isError"] is True
        texts[probe] = _tool_text(result).replace(probe, "<id>")
    # Same answer for her and for a Faithful: probing cannot tell them apart.
    assert texts[SECRET] == texts["p04"]
    for pid in ("p04", "p05", "p09"):
        assert pid not in texts[SECRET]


def test_murder_tool_errors_are_unchanged_outside_secret_traitor_games() -> None:
    from tests.test_ie_s2_runnable_p4b import _engine, _state

    engine = _engine(_state(count=8, traitors=3), ruleset_id="uk_s3")
    state = engine.game_state
    context = {"player": state.get_player("p00"), "player_id": "p00", "game_state": state}
    result = choose_murder_victim({"victim_player_id": "p01", "reasoning": "x"}, context)
    assert result["isError"] is True and "Must be an alive Faithful" in _tool_text(result)
    ok = choose_murder_victim({"victim_player_id": "p03", "reasoning": "x"}, context)
    assert not ok.get("isError") and context["murder_choice"]["victim"] == "p03"


def test_concordia_murder_options_respect_the_allowed_set() -> None:
    engine = _uk4_engine(count=10)
    state = engine.game_state
    regular = state.get_player("p00")
    assert legal_murder_targets(state, regular, {"p06", "p07"}) == ["p06", "p07"]
    # No allowed set while she is concealed: nothing to offer a regular.
    assert legal_murder_targets(state, regular) == []
    # She knows the whole team; the regulars' Faithful list is no secret to her.
    assert legal_murder_targets(state, state.get_player(SECRET)) == [
        f"p{i:02d}" for i in range(4, 10)
    ]


# --- finding 4: GM opening ------------------------------------------------------


@pytest.mark.asyncio
async def test_gm_opening_cannot_recover_her_by_set_difference() -> None:
    engine = _uk4_engine(count=22)
    calls = []

    async def record(players, traitors, faithful):
        calls.append((list(players), list(traitors), list(faithful)))
        return "start"

    engine.gm.announce_game_start_async = record
    await engine._bootstrap_lifecycle_async()
    (players, traitors, faithful), = calls
    secret_name = engine.game_state.get_player(SECRET).name
    assert len(players) == 22 and len(traitors) + len(faithful) == 22
    assert set(players) == set(traitors) | set(faithful)
    assert not set(traitors) & set(faithful)
    assert secret_name not in traitors
    assert sorted(traitors) == ["P00", "P01", "P02"]


# --- finding 8 (Secret Traitor half): pair / early-recruit proposer leak ---------


@pytest.mark.parametrize("mode", ["duel", "accomplice_trial", "early_recruit_chooses_murder"])
def test_secret_traitor_cannot_combine_with_conclave_style_recruitment(mode) -> None:
    profile = _raw_profile()
    recruitment = profile["mechanics"]["recruitment"]
    recruitment["modes"] = [*recruitment["modes"], mode]
    with pytest.raises(RulesetError, match="secret_traitor"):
        validate_ruleset(profile)


def test_shipped_uk_s4_still_validates() -> None:
    validate_ruleset(_raw_profile())


# --- finding 9 (Secret Traitor half): concealment after GAME_END ------------------


@pytest.mark.asyncio
async def test_secret_traitor_is_unconcealed_on_the_game_ended_record(tmp_path) -> None:
    engine = _uk4_engine(count=10)  # power end never scheduled
    state = engine.game_state
    for pid in ("p01", "p02", "p05", "p06", "p07", "p08"):
        state.get_player(pid).alive = False
    assert [p.id for p in state.alive_players] == ["p00", SECRET, "p04", "p09"]
    assert state.concealed_traitor_ids == [SECRET]
    engine.event_bus = EventBus(session_id="f1_game_end", base_dir=tmp_path)
    engine._emit_session_started()
    state.phase = GamePhase.ROUNDTABLE
    assert engine._enter_finale_at_entry_count(reason="test_entry") is True
    assert await engine._run_final_firepit_async() is Role.TRAITOR
    assert state.finale.status is FinaleStatus.ENDED

    await engine._run_game_end_async()

    assert state.concealed_traitor_ids == []
    assert state.secret_traitor_record["end_reason"] == "game_ended"
    assert state.secret_traitor_record["power_ended_day"] == state.day
    ended = [r for r in engine.event_bus.read_canonical() if r["type"] == "game_ended"]
    assert len(ended) == 1
    knowledge = ended[0]["knowledge"]
    assert "concealed_traitor_ids" not in knowledge
    audience = project_knowledge(knowledge, mode="audience", viewer_id="p04")
    assert sorted(audience["living_traitor_team"]) == ["p00", SECRET]
    roles = {i["id"]: i["role_visible"] for i in audience["roster"]}
    assert roles[SECRET] == "traitor"
    assert state.prize_award["recipient_ids"] == ["p00", SECRET]

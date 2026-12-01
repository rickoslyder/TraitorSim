"""S1: player SDK tool schemas reach the model with their declared types.

claude_agent_sdk forwards a dict ``input_schema`` unchanged only when it is a
full JSON Schema object; a bare ``{param: {...}}`` mapping is coerced to
``{param: {"type": "string"}}`` with every param required. That silently broke
Round Table statements (array param) and pardons (integer day) in live games.

Offline only: no model is called.
"""

from __future__ import annotations

import asyncio

import pytest
from claude_agent_sdk import _build_input_schema

from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.core.enums import GamePhase
from src.traitorsim.mcp import game_tools
from src.traitorsim.mcp.sdk_tools import create_game_tools_for_player
from tests.test_us_s5_accomplice_and_pardon_p4f import _nb_engine


def _agent(pid: str = "p01", day: int = 3) -> PlayerAgentSDK:
    engine = _nb_engine(day=day)
    state = engine.game_state
    return PlayerAgentSDK(state.get_player(pid), state, config=engine.config)


def _tools(agent: PlayerAgentSDK):
    return {t.name: t for t in create_game_tools_for_player(agent.tool_context)}


# What each validator in game_tools actually accepts, per parameter.
EXPECTED_TYPES = {
    "submit_finale_decision": {
        "finale_round": "integer",
        "decision": "string",
        "explanation": "string",
    },
    "cast_finale_banishment_vote": {
        "finale_round": "integer",
        "subround": "string",
        "target_player_id": "string",
        "explanation": "string",
    },
    "choose_seer_target": {"directive_id": "string", "target_player_id": "string"},
    "decide_recruitment": {
        "directive_id": "string",
        "mode": "string",
        "decision": "boolean",
        "reasoning": "string",
    },
    "decide_pardon": {
        "day": "integer",
        "banished_player_id": "string",
        "decision": "boolean",
        "reasoning": "string",
    },
    "decide_shield_disclosure": {
        "grant_id": "string",
        "mode": "string",
        "told_player_ids": "array",
        "reasoning": "string",
    },
    "make_public_roundtable_statement": {
        "stage": "string",
        "subject_player_id": "string",
        "text": "string",
        "responds_to_statement_ids": "array",
    },
    "get_game_state": {},
    "get_my_suspicions": {},
    "cast_vote": {"target_player_id": "string", "reasoning": "string"},
    "choose_murder_victim": {"victim_player_id": "string", "reasoning": "string"},
    "update_suspicion": {"player_id": "string", "new_score": "number", "reason": "string"},
    "get_player_info": {"player_id": "string"},
}

EXPECTED_ENUMS = {
    ("submit_finale_decision", "decision"): ["end", "banish"],
    ("cast_finale_banishment_vote", "subround"): ["initial", "runoff"],
    ("make_public_roundtable_statement", "stage"): ["accusation", "defence"],
}


def test_every_registered_tool_has_an_expected_contract() -> None:
    assert set(_tools(_agent())) == set(EXPECTED_TYPES)
    assert set(game_tools.TOOL_DEFINITIONS) == set(EXPECTED_TYPES)


@pytest.mark.parametrize("name", sorted(EXPECTED_TYPES))
def test_wire_schema_is_the_declared_full_json_schema(name: str) -> None:
    tool = _tools(_agent())[name]
    wire = _build_input_schema(tool)
    declared = game_tools.TOOL_DEFINITIONS[name]["parameters"]
    assert wire == declared
    assert wire["type"] == "object"
    props = wire["properties"]
    assert {p: s["type"] for p, s in props.items()} == EXPECTED_TYPES[name]
    assert set(wire["required"]) <= set(props)
    for (tool_name, param), enum in EXPECTED_ENUMS.items():
        if tool_name == name:
            assert props[param]["enum"] == enum


def test_typed_constraints_survive_to_the_wire() -> None:
    tools = _tools(_agent())
    rt = _build_input_schema(tools["make_public_roundtable_statement"])
    refs = rt["properties"]["responds_to_statement_ids"]
    assert refs["items"] == {"type": "string"}
    assert "responds_to_statement_ids" not in rt["required"]
    assert rt["properties"]["text"]["minLength"] == 1
    assert rt["properties"]["text"]["maxLength"] == game_tools.MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH
    sus = _build_input_schema(tools["update_suspicion"])["properties"]["new_score"]
    assert (sus["minimum"], sus["maximum"]) == (0.0, 1.0)
    rec = _build_input_schema(tools["decide_recruitment"])["properties"]["mode"]
    assert "accomplice_trial" in rec["enum"]


def test_tools_do_not_share_schema_objects_with_tool_definitions() -> None:
    tool = _tools(_agent())["make_public_roundtable_statement"]
    assert tool.input_schema is not game_tools.TOOL_DEFINITIONS[
        "make_public_roundtable_statement"
    ]["parameters"]


# --- handler regressions ------------------------------------------------------


def _accusation_agent() -> PlayerAgentSDK:
    agent = _agent("p01")
    agent.game_state.phase = GamePhase.ROUNDTABLE
    agent.tool_context["active_roundtable_stage"] = "accusation"
    agent.tool_context["public_roundtable_transcript"] = []
    agent.tool_context["required_response_statement_ids"] = []
    return agent


@pytest.mark.parametrize("refs", [[], None, "[]"])
def test_roundtable_accusation_with_empty_refs_passes_the_handler(refs) -> None:
    agent = _accusation_agent()
    args = {"stage": "accusation", "subject_player_id": "p02", "text": "p02 dodged my question."}
    if refs is not None:
        args["responds_to_statement_ids"] = refs
    tool = _tools(agent)["make_public_roundtable_statement"]
    result = asyncio.run(tool.handler(args))
    assert "isError" not in result, result
    assert agent.tool_context["roundtable_statement_result"] == {
        "subject_player_id": "p02",
        "text": "p02 dodged my question.",
        "responds_to_statement_ids": [],
    }


@pytest.mark.parametrize("refs", ["", '"[]"', "not json", '{"a": 1}', "[1]", 5])
def test_roundtable_refs_still_reject_non_list_values(refs) -> None:
    agent = _accusation_agent()
    args = {
        "stage": "accusation",
        "subject_player_id": "p02",
        "text": "p02 dodged my question.",
        "responds_to_statement_ids": refs,
    }
    result = game_tools.make_public_roundtable_statement(args, agent.tool_context)
    assert result.get("isError") is True
    assert "roundtable_statement_result" not in agent.tool_context


def test_pardon_with_integer_day_passes_the_handler_and_string_day_does_not() -> None:
    engine = _nb_engine(day=6)
    state = engine.game_state
    engine.grant_pardon(holder_id="p05", day=6)
    state.phase = GamePhase.ROUNDTABLE
    state.pardon_record["banished_candidate_id"] = "p00"
    agent = PlayerAgentSDK(state.get_player("p05"), state, config=engine.config)
    agent.tool_context["active_pardon_offer"] = {"day": 6, "banished_player_id": "p00"}
    tool = _tools(agent)["decide_pardon"]
    ok = asyncio.run(
        tool.handler(
            {"day": 6, "banished_player_id": "p00", "decision": True, "reasoning": "Keep them."}
        )
    )
    assert "isError" not in ok, ok
    assert agent.tool_context["pardon_decision_result"]["decision"] is True

    agent.tool_context.pop("pardon_decision_result")
    bad = game_tools.decide_pardon(
        {"day": "6", "banished_player_id": "p00", "decision": True, "reasoning": "x"},
        agent.tool_context,
    )
    assert bad.get("isError") is True


@pytest.mark.parametrize("score", ["high", None, True, [0.5]])
def test_update_suspicion_rejects_non_numeric_scores_without_raising(score) -> None:
    agent = _agent("p01")
    result = game_tools.update_suspicion(
        {"player_id": "p02", "new_score": score, "reason": "x"}, agent.tool_context
    )
    assert result.get("isError") is True


def test_update_suspicion_number_passes_the_handler() -> None:
    agent = _agent("p01")
    tool = _tools(agent)["update_suspicion"]
    result = asyncio.run(
        tool.handler({"player_id": "p02", "new_score": 0.7, "reason": "Evasive."})
    )
    assert "isError" not in result, result
    assert agent.game_state.trust_matrix.get_suspicion("p01", "p02") == pytest.approx(0.7)

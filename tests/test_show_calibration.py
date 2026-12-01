"""Show-calibrated speech length and vote independence.

See docs/playtests/2026-11-show-spirit-calibration.md. Offline only: model
queries are monkeypatched or replaced with scripted agents.
"""

from __future__ import annotations

import collections

import pytest

from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.deliberation import (
    BALLOT_WORD_LIMIT,
    TURN_BUDGETS,
    turn_length,
    turn_word_limit,
    word_count,
)
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix
from src.traitorsim.mcp import game_tools


def _state(day=3, extraversion=None):
    state = GameState(day=day, phase=GamePhase.ROUNDTABLE)
    state.players = [
        Player(
            f"p{i:02d}",
            f"Name{i:02d}",
            Role.TRAITOR if i in (2, 5) else Role.FAITHFUL,
            personality=(
                {"extraversion": extraversion[i]} if extraversion is not None else {}
            ),
        )
        for i in range(8)
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    return state


def _engine(state, agents=(), seed=11):
    engine = GameEngineAsync(
        GameConfig(
            total_players=len(state.players),
            num_traitors=2,
            enable_event_log=False,
            voice_mode="disabled",
            game_seed=seed,
        )
    )
    engine.game_state = state
    state.game_seed = seed
    engine.player_agents = {a.player.id: a for a in agents}
    return engine


# --- turn length draw ------------------------------------------------------


def test_turn_length_is_deterministic():
    args = ({"extraversion": 0.6}, "accusation", 0, 7, 3, "p01")
    assert turn_length(*args) == turn_length(*args)


def test_defence_length_scales_with_accusers():
    quiet = {"extraversion": 0.0}
    assert turn_length(quiet, "defence", 3, 1, 1, "p01") == "speech"
    assert turn_length(quiet, "defence", 4, 1, 1, "p01") == "speech"
    assert turn_length(quiet, "defence", 2, 1, 1, "p01") == "long"
    assert turn_length(quiet, "defence", 1, 1, 1, "p01") in {"short", "medium"}


def test_accusations_are_mostly_short_and_extraverts_talk_longer():
    def mix(extraversion):
        return collections.Counter(
            turn_length({"extraversion": extraversion}, "accusation", 0, seed, day, f"p{i}")
            for seed in range(20)
            for day in range(1, 11)
            for i in range(10)
        )

    quiet, loud, typical = mix(0.1), mix(0.9), mix(0.5)
    n = sum(typical.values())
    assert typical["short"] / n > 0.5
    assert 0 < typical["long"] / n < 0.2
    assert loud["long"] > 3 * quiet["long"]
    assert loud["short"] < quiet["short"]


def test_missing_or_bad_personality_falls_back_to_middle():
    for personality in (None, {}, {"extraversion": "loud"}):
        assert turn_length(personality, "accusation", 0, 1, 1, "p01") in TURN_BUDGETS


# --- tool-side length refusal ---------------------------------------------


def _statement_context(state, budget=None):
    context = {
        "player_id": "p01",
        "player": state.get_player("p01"),
        "game_state": state,
        "active_roundtable_stage": "accusation",
        "public_roundtable_transcript": [],
        "required_response_statement_ids": [],
    }
    if budget is not None:
        context["statement_word_budget"] = budget
    return context


def _words(n):
    return " ".join(["word"] * n)


def test_over_budget_statement_is_refused_once_then_accepted():
    state = _state()
    context = _statement_context(state, budget=TURN_BUDGETS["short"])
    args = {
        "stage": "accusation",
        "subject_player_id": "p03",
        "text": _words(turn_word_limit(TURN_BUDGETS["short"]) + 1),
        "responds_to_statement_ids": [],
    }
    first = game_tools.make_public_roundtable_statement(args, context)
    assert first.get("isError") is True and "shorter" in first["content"][0]["text"]
    assert "roundtable_statement_result" not in context
    second = game_tools.make_public_roundtable_statement(args, context)
    assert "isError" not in second
    assert context["roundtable_statement_result"]["text"] == args["text"]


def test_statement_within_budget_or_without_budget_is_accepted():
    state = _state()
    for budget, words in ((TURN_BUDGETS["long"], 80), (None, 90)):
        context = _statement_context(state, budget=budget)
        args = {
            "stage": "accusation",
            "subject_player_id": "p03",
            "text": _words(words),
            "responds_to_statement_ids": [],
        }
        assert "isError" not in game_tools.make_public_roundtable_statement(args, context)


def _vote_context(state):
    return {
        "player_id": "p01",
        "player": state.get_player("p01"),
        "game_state": state,
        "active_ballot_round": {
            "round_id": "ordinary",
            "eligible": True,
            "allowed_target_ids": ["p03", "p04"],
        },
    }


def test_long_vote_explanation_is_refused_once_then_accepted():
    state = _state()
    context = _vote_context(state)
    args = {"target_player_id": "p03", "reasoning": _words(BALLOT_WORD_LIMIT + 10)}
    first = game_tools.cast_vote(args, context)
    assert first.get("isError") is True and "vote explanation" in first["content"][0]["text"]
    assert "vote_result" not in context
    second = game_tools.cast_vote(args, context)
    assert "isError" not in second
    assert context["vote_result"]["target"] == "p03"


def test_show_length_vote_explanation_is_accepted_first_time():
    state = _state()
    context = _vote_context(state)
    reasoning = "Name03, I'm sorry. You went quiet the moment the mission failed, and that's all I've got."
    assert word_count(reasoning) < BALLOT_WORD_LIMIT
    result = game_tools.cast_vote({"target_player_id": "p03", "reasoning": reasoning}, context)
    assert "isError" not in result


# --- engine wiring ---------------------------------------------------------


class _SpyAgent:
    def __init__(self, player, state):
        self.player = player
        self._state = state
        self.tool_context = {}
        self.calls = []

    async def make_public_roundtable_statement_async(
        self, stage, public_transcript, accusation_statement_ids=None
    ):
        self.calls.append(
            {
                "stage": stage,
                "length": self.tool_context.get("statement_length"),
                "budget": self.tool_context.get("statement_word_budget"),
                "n_accusations": len(accusation_statement_ids or []),
            }
        )
        if stage == "defence":
            return {
                "subject_player_id": self.player.id,
                "text": "Not me.",
                "responds_to_statement_ids": list(accusation_statement_ids or []),
            }
        target = "p03" if self.player.id != "p03" else "p04"
        return {"subject_player_id": target, "text": "Why so quiet?", "responds_to_statement_ids": []}


@pytest.mark.asyncio
async def test_engine_sets_a_budget_per_turn_and_clears_it():
    state = _state(extraversion=[0.5] * 8)
    agents = [_SpyAgent(p, state) for p in state.players]
    engine = _engine(state, agents)
    await engine._run_public_deliberation_async()
    calls = [c for a in agents for c in a.calls]
    assert calls
    for call in calls:
        assert call["length"] in TURN_BUDGETS
        assert call["budget"] == TURN_BUDGETS[call["length"]]
        if call["stage"] == "defence" and call["n_accusations"] >= 3:
            assert call["length"] == "speech"
    for agent in agents:
        assert "statement_length" not in agent.tool_context
        assert "statement_word_budget" not in agent.tool_context
        assert game_tools.PUBLIC_LENGTH_REJECTED not in agent.tool_context


# --- prompts ---------------------------------------------------------------


def _sdk_agent(pid="p03"):
    state = _state()
    engine = _engine(state)
    player = state.get_player(pid)
    assert player is not None
    return PlayerAgentSDK(player, state, config=engine.config)


@pytest.mark.asyncio
async def test_statement_prompt_carries_the_turn_length(monkeypatch):
    agent = _sdk_agent()
    agent.tool_context["statement_length"] = "short"
    agent.tool_context["statement_word_budget"] = TURN_BUDGETS["short"]
    prompts = []

    async def fake_query(prompt):
        prompts.append(prompt)

    monkeypatch.setattr(agent, "_query_with_fallback", fake_query)
    await agent.make_public_roundtable_statement_async("accusation", [], [])
    assert "This turn is short" in prompts[0]
    assert f"About {TURN_BUDGETS['short']} words" in prompts[0]


@pytest.mark.asyncio
async def test_vote_prompt_asks_for_show_style_and_independence(monkeypatch):
    agent = _sdk_agent()
    agent.tool_context["active_ballot_round"] = {
        "round_id": "ordinary",
        "eligible": True,
        "allowed_target_ids": ["p01", "p04"],
    }
    prompts = []

    async def fake_query(prompt):
        prompts.append(prompt)

    monkeypatch.setattr(agent, "_query_with_fallback", fake_query)
    await agent.cast_vote_async()
    prompt = prompts[0]
    assert "one or two short" in prompt
    assert "Vote your own read, not the room's" in prompt

"""Breakfast: a murder stopped by a Shield becomes a public clue."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    GameState,
    Player,
    ShieldGrantRequest,
    ShieldVisibility,
    TrustMatrix,
)


def _engine(visibility, target):
    state = GameState(day=2, phase=GamePhase.TURRET)
    state.players = [
        Player("p01", "Ada", Role.TRAITOR),
        Player("p02", "Ben", Role.FAITHFUL),
        Player("p03", "Cy", Role.FAITHFUL),
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    state.apply_shield_grants(
        [ShieldGrantRequest("p03", 2, visibility)],
        awarded_day=2, maximum_holders=1, enabled=True,
    )
    state.resolve_shields_for_murder_cycle(2, target)
    state.day = 3
    engine = GameEngineAsync(GameConfig(total_players=3, num_traitors=1,
        voice_mode="disabled", gemini_api_key=None, anthropic_api_key=None))
    engine.game_state = state
    engine.logger = MagicMock()
    engine.player_agents = {}
    engine._parallel_reflection_async = AsyncMock()
    engine._publish_event_once = lambda *a, **k: True
    return engine, state


def _facts(state):
    return [e for e in state.public_day_record if e["kind"] == "shield_blocked_murder"]


@pytest.mark.asyncio
async def test_secret_shield_block_is_anonymous_clue():
    engine, state = _engine(ShieldVisibility.PRIVATE, "p03")
    await engine._run_breakfast_phase_async()
    [fact] = _facts(state)
    assert "player_id" not in fact
    [events] = engine._parallel_reflection_async.await_args.args
    assert "Cy" not in events[0] and "Shield" in events[0]


@pytest.mark.asyncio
async def test_public_shield_block_names_holder():
    engine, state = _engine(ShieldVisibility.PUBLIC, "p03")
    await engine._run_breakfast_phase_async()
    [fact] = _facts(state)
    assert fact["player_id"] == "p03"


@pytest.mark.asyncio
async def test_unused_shield_gives_no_clue():
    engine, state = _engine(ShieldVisibility.PRIVATE, None)
    await engine._run_breakfast_phase_async()
    assert _facts(state) == []
    engine._parallel_reflection_async.assert_not_awaited()


@pytest.mark.asyncio
async def test_round_table_summary_carries_clue():
    from src.traitorsim.core.deliberation import public_record_summary

    engine, state = _engine(ShieldVisibility.PRIVATE, "p03")
    await engine._run_breakfast_phase_async()
    text = public_record_summary(state)
    assert "Shield (holder not named) stopped" in text and "Cy" not in text

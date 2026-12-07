"""Characterization tests pinning existing engine & decision registry behavior
before Architectural Hardening Phase 1 refactoring.
"""

import asyncio
from collections import Counter
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.decision_registry import DecisionRegistry, DecisionType
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix


def _make_state(num_players: int = 6, num_traitors: int = 2) -> GameState:
    state = GameState()
    players = [
        Player(
            id=f"player_{i:02d}",
            name=f"Player{i + 1}",
            role=Role.TRAITOR if i < num_traitors else Role.FAITHFUL,
        )
        for i in range(num_players)
    ]
    state.players = players
    state.trust_matrix = TrustMatrix([p.id for p in players])
    return state


class TestWinConditionCharacterization:
    def test_faithful_win_when_zero_traitors(self):
        state = _make_state(5, 1)
        state.players[0].alive = False
        assert state.check_win_condition() == Role.FAITHFUL

    def test_traitor_win_at_parity(self):
        state = _make_state(4, 2)
        assert state.check_win_condition() == Role.TRAITOR

    def test_traitor_win_at_majority(self):
        state = _make_state(5, 3)
        assert state.check_win_condition() == Role.TRAITOR

    def test_ongoing_when_faithful_strictly_outnumber_traitors(self):
        state = _make_state(5, 2)
        assert state.check_win_condition() is None


class TestAsyncEnginePhasesCharacterization:
    @pytest.mark.asyncio
    async def test_roundtable_banishes_top_voted_and_consumes_dagger(self):
        cfg = GameConfig(total_players=5, num_traitors=1, endgame_reveal_roles=True)
        engine = GameEngineAsync(cfg)
        engine.game_state = _make_state(5, 1)
        engine.game_state.set_phase_from_snapshot(GamePhase.SOCIAL)
        engine.game_state.players[0].has_dagger = True  # double vote

        # Stub GM & agents
        engine.gm.announce_banishment_async = AsyncMock(return_value="Banished!")
        engine._parallel_reflection_async = AsyncMock()
        # player_00 (dagger=2) votes player_03; others split -> player_03 gets 3 vs 2
        engine._collect_votes_parallel_async = AsyncMock(
            return_value={
                "player_00": "player_03",
                "player_01": "player_02",
                "player_02": "player_01",
                "player_03": "player_02",
                "player_04": "player_03",
            }
        )

        await engine._run_roundtable_phase_async()

        assert engine.game_state.phase == GamePhase.ROUNDTABLE
        assert engine.game_state.get_player("player_03").alive is False
        assert engine.game_state.players[0].has_dagger is False
        assert "Player4" in engine.game_state.banished_players
        assert len(engine.game_state.vote_history) == 1

    @pytest.mark.asyncio
    async def test_roundtable_tie_triggers_revote(self):
        cfg = GameConfig(total_players=4, num_traitors=1, endgame_reveal_roles=True)
        engine = GameEngineAsync(cfg)
        engine.game_state = _make_state(4, 1)
        engine.game_state.set_phase_from_snapshot(GamePhase.SOCIAL)
        engine.gm.announce_banishment_async = AsyncMock(return_value="Banished!")
        engine._parallel_reflection_async = AsyncMock()

        # First call: 2-2 tie between player_02 and player_03; revote breaks to player_02
        engine._collect_votes_parallel_async = AsyncMock(
            side_effect=[
                {
                    "player_00": "player_02",
                    "player_01": "player_02",
                    "player_02": "player_03",
                    "player_03": "player_03",
                },
                {
                    "player_00": "player_02",
                    "player_01": "player_02",
                    "player_02": "player_03",
                    "player_03": "player_02",
                },
            ]
        )

        await engine._run_roundtable_phase_async()

        assert engine.game_state.get_player("player_02").alive is False
        assert engine._collect_votes_parallel_async.await_count == 2

    @pytest.mark.asyncio
    async def test_turret_shield_blocks_murder_and_consumes_shield(self):
        cfg = GameConfig(total_players=5, num_traitors=1)
        engine = GameEngineAsync(cfg)
        engine.game_state = _make_state(5, 1)
        engine.game_state.set_phase_from_snapshot(GamePhase.ROUNDTABLE)
        victim = engine.game_state.get_player("player_02")
        victim.has_shield = True

        mock_traitor_agent = MagicMock()
        mock_traitor_agent.player = engine.game_state.get_player("player_00")
        mock_traitor_agent.choose_murder_victim_async = AsyncMock(return_value="player_02")
        engine.player_agents = {"player_00": mock_traitor_agent}

        await engine._run_turret_phase_async()

        assert engine.game_state.phase == GamePhase.TURRET
        assert victim.alive is True
        assert victim.has_shield is False
        assert engine.game_state.last_murder_victim is None
        assert len(engine.game_state.murdered_players) == 0

    @pytest.mark.asyncio
    async def test_turret_murders_unshielded_faithful(self):
        cfg = GameConfig(total_players=5, num_traitors=1)
        engine = GameEngineAsync(cfg)
        engine.game_state = _make_state(5, 1)
        engine.game_state.set_phase_from_snapshot(GamePhase.ROUNDTABLE)

        mock_traitor_agent = MagicMock()
        mock_traitor_agent.player = engine.game_state.get_player("player_00")
        mock_traitor_agent.choose_murder_victim_async = AsyncMock(return_value="player_02")
        engine.player_agents = {"player_00": mock_traitor_agent}

        await engine._run_turret_phase_async()

        victim = engine.game_state.get_player("player_02")
        assert victim.alive is False
        assert engine.game_state.last_murder_victim == victim.name
        assert victim.name in engine.game_state.murdered_players


class TestDecisionRegistryCharacterization:
    @pytest.mark.asyncio
    async def test_request_and_submit_decision_happy_path(self):
        registry = DecisionRegistry()
        sent = []

        async def send_to_player(game_id, player_id, message):
            sent.append((game_id, player_id, message))

        registry.set_send_to_player_callback(send_to_player)

        async def requester():
            return await registry.request_decision(
                game_id="g1",
                player_id="p1",
                decision_type=DecisionType.VOTE,
                context={"candidates": ["p2", "p3"]},
                timeout_seconds=5,
            )

        task = asyncio.create_task(requester())
        await asyncio.sleep(0)
        assert len(sent) == 1
        decision_id = sent[0][2]["decision_id"]

        # Wrong player rejected
        assert await registry.submit_decision("g1", "p2", {"decision_id": decision_id, "vote": "p3"}) is False
        # Correct player accepted
        assert await registry.submit_decision("g1", "p1", {"decision_id": decision_id, "result": {"vote": "p2"}}) is True
        # Duplicate rejected
        assert await registry.submit_decision("g1", "p1", {"decision_id": decision_id, "result": {"vote": "p3"}}) is False

        result = await task
        assert result == {"vote": "p2"}

    @pytest.mark.asyncio
    async def test_request_decision_timeout(self):
        registry = DecisionRegistry()
        with pytest.raises(TimeoutError):
            await registry.request_decision(
                game_id="g1",
                player_id="p1",
                decision_type=DecisionType.VOTE,
                context={},
                timeout_seconds=0.01,
            )

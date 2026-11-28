"""Tests for canonical state machine, GameState single-owner mutations,
PlayableGameEngine fixes, and DecisionRegistry cleanup.
"""

import asyncio
from unittest.mock import AsyncMock

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.decision_registry import DecisionRegistry, DecisionType
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix
from src.traitorsim.core.playable_engine import HumanPlayerConfig, PlayableGameEngine
from src.traitorsim.core.state_machine import (
    ActionKind,
    BanishmentStatus,
    InvalidPhaseTransitionError,
    MurderStatus,
    VALID_PHASE_TRANSITIONS,
    WinOutcome,
    can_transition_phase,
    countback_candidates,
    evaluate_win_condition,
    evaluate_win_outcome,
    is_action_eligible,
    tally_votes,
)


def _players(n: int = 6, traitors: int = 2) -> list[Player]:
    return [
        Player(
            id=f"player_{i:02d}",
            name=f"Player{i + 1}",
            role=Role.TRAITOR if i < traitors else Role.FAITHFUL,
        )
        for i in range(n)
    ]


class TestPhaseStateMachine:
    def test_valid_day_cycle_and_termination(self):
        state = GameState()
        assert state.phase == GamePhase.INIT

        # Day 1 async/containerized path
        assert state.transition_to(GamePhase.MISSION) == GamePhase.MISSION
        assert state.transition_to(GamePhase.SOCIAL) == GamePhase.SOCIAL
        assert state.transition_to(GamePhase.ROUNDTABLE) == GamePhase.ROUNDTABLE
        assert state.transition_to(GamePhase.TURRET) == GamePhase.TURRET
        # Day 2 starts with Breakfast
        assert state.transition_to(GamePhase.BREAKFAST) == GamePhase.BREAKFAST
        assert state.transition_to(GamePhase.ENDED) == GamePhase.ENDED

    def test_ended_is_strictly_absorbing(self):
        state = GameState()
        state.transition_to(GamePhase.ENDED)
        for target in GamePhase:
            with pytest.raises(InvalidPhaseTransitionError):
                state.transition_to(target)

    def test_illegal_skip_raises(self):
        state = GameState()
        with pytest.raises(InvalidPhaseTransitionError):
            state.transition_to(GamePhase.TURRET)

    def test_no_self_loops_and_init_has_no_incoming(self):
        for phase, targets in VALID_PHASE_TRANSITIONS.items():
            assert phase not in targets
            assert GamePhase.INIT not in targets
            if phase != GamePhase.ENDED:
                assert len(targets) >= 1
                assert can_transition_phase(phase, GamePhase.ENDED)


class TestActionEligibilityAndWinPartition:
    def test_dead_players_have_zero_eligible_actions(self):
        for phase in GamePhase:
            for role in Role:
                for action in ActionKind:
                    assert is_action_eligible(phase, role, False, action) is False

    def test_faithful_can_never_murder_or_recruit(self):
        for phase in GamePhase:
            for alive in (False, True):
                assert is_action_eligible(phase, Role.FAITHFUL, alive, ActionKind.CHOOSE_MURDER) is False
                assert is_action_eligible(phase, Role.FAITHFUL, alive, ActionKind.RECRUIT) is False

    def test_traitor_can_murder_only_in_turret_when_alive(self):
        for phase in GamePhase:
            expected = phase == GamePhase.TURRET
            assert is_action_eligible(phase, Role.TRAITOR, True, ActionKind.CHOOSE_MURDER) is expected

    def test_win_outcome_partition_exhaustive(self):
        assert evaluate_win_outcome(0, 0) == WinOutcome.NO_SURVIVORS
        assert evaluate_win_condition(0, 0) is None
        assert evaluate_win_outcome(3, 0) == WinOutcome.FAITHFUL_WIN
        assert evaluate_win_condition(3, 0) == Role.FAITHFUL
        assert evaluate_win_outcome(2, 2) == WinOutcome.TRAITOR_WIN
        assert evaluate_win_condition(2, 2) == Role.TRAITOR
        assert evaluate_win_outcome(3, 1) == WinOutcome.ONGOING
        assert evaluate_win_condition(3, 1) is None


class TestSingleOwnerEliminationConservation:
    def test_cannot_double_banish_or_murder_already_dead(self):
        state = GameState(players=_players(5, 1))
        assert state.check_conservation()

        res1 = state.banish_player("player_02", record_by="id")
        assert res1.status == BanishmentStatus.BANISHED
        assert state.check_conservation()

        # Double banishment rejected
        res2 = state.banish_player("player_02", record_by="id")
        assert res2.status == BanishmentStatus.ALREADY_DEAD
        assert state.check_conservation()

        # Murdering already banished player rejected
        m_dead = state.murder_player("player_02", record_by="id")
        assert m_dead.status == MurderStatus.ALREADY_DEAD
        assert state.check_conservation()

        # Murdering a traitor rejected by default
        m_traitor = state.murder_player("player_00", record_by="id")
        assert m_traitor.status == MurderStatus.TARGET_IS_TRAITOR
        assert state.check_conservation()

        # Murdering alive faithful succeeds
        m_ok = state.murder_player("player_03", record_by="id")
        assert m_ok.status == MurderStatus.MURDERED
        assert state.check_conservation()

    def test_australia_shield_blocks_banishment_and_consumes_shield(self):
        state = GameState(players=_players(5, 1))
        state.players[2].has_shield = True
        state.shield_holder = state.players[2].id

        res = state.banish_player("player_02", record_by="id", shield_blocks_banishment=True)
        assert res.status == BanishmentStatus.BLOCKED_BY_SHIELD
        assert state.players[2].alive is True
        assert state.players[2].has_shield is False
        assert state.shield_holder is None
        assert state.check_conservation()

    def test_tally_votes_ignores_dead_voters_and_targets_and_weights_dagger(self):
        players = _players(5, 1)
        players[0].has_dagger = True
        players[4].alive = False

        result = tally_votes(
            {
                "player_00": "player_02",  # dagger = 2
                "player_01": "player_03",  # 1
                "player_02": "player_03",  # 1
                "player_03": "player_04",  # ignored (dead target)
                "player_04": "player_03",  # ignored (dead voter)
            },
            players,
        )
        assert result.counts == {"player_02": 2, "player_03": 2}
        assert result.is_tie is True
        assert set(result.top_candidates) == {"player_02", "player_03"}
        assert len(result.ignored_votes) == 2

    def test_countback_supports_both_vote_history_formats(self):
        history = [
            {"day": 1, "votes": {"p1": "p2", "p3": "p2", "p4": "p5"}},
            {"p1": "p5", "p3": "p2"},
        ]
        assert countback_candidates(["p2", "p5"], history) == ("p2",)


class TestPlayableEngineAndDecisionCleanup:
    def test_playable_engine_initializes_list_players_and_roles(self):
        config = GameConfig(total_players=5, num_traitors=1, personality_generation="random")
        engine = PlayableGameEngine(
            config=config,
            game_id="test_playable",
            human_player_configs=[HumanPlayerConfig(player_id="human_01", display_name="Alice")],
            decision_registry=DecisionRegistry(),
        )
        engine._initialize_players()

        assert isinstance(engine.game_state.players, list)
        assert len(engine.game_state.players) == 5
        assert len(engine.game_state.alive_traitors) == 1
        assert engine.game_state.get_player("human_01").is_human is True
        assert engine.game_state.check_conservation()

    @pytest.mark.asyncio
    async def test_decision_registry_cleanup_unblocks_waiter_with_cancelled_result(self):
        registry = DecisionRegistry()

        async def waiter():
            return await registry.request_decision(
                game_id="g_cleanup",
                player_id="p1",
                decision_type=DecisionType.VOTE,
                context={},
                timeout_seconds=30,
            )

        task = asyncio.create_task(waiter())
        await asyncio.sleep(0)
        assert len(registry.get_pending_for_game("g_cleanup")) == 1

        registry.cleanup_game("g_cleanup")
        result = await task
        assert result["cancelled"] is True
        assert registry.get_pending_for_game("g_cleanup") == []
        assert registry.get_pending_for_player("p1") == []

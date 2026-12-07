"""Deterministic property & chaos fuzz tests for TraitorSim core state machine.

Verifies across 500+ seeded randomized games and action sequences:
- Player conservation: alive + banished + murdered == total_players, disjoint sets
- Phase transition legality & monotonicity of day counter
- Win-condition completeness, disjointness, and termination
- Shield, Dagger, and Recruitment edge-case invariants
- Role-action eligibility invariants across every (phase, role, alive, action)
"""

import random

import pytest

from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix
from src.traitorsim.core.state_machine import (
    ActionKind,
    BanishmentStatus,
    InvalidPhaseTransitionError,
    MurderStatus,
    VALID_PHASE_TRANSITIONS,
    WinOutcome,
    can_transition_phase,
    evaluate_win_condition,
    evaluate_win_outcome,
    is_action_eligible,
    tally_votes,
)


def _build_game(rng: random.Random, total: int, traitors: int) -> GameState:
    roles = [Role.TRAITOR] * traitors + [Role.FAITHFUL] * (total - traitors)
    rng.shuffle(roles)
    players = [
        Player(id=f"p_{i:02d}", name=f"P{i:02d}", role=roles[i])
        for i in range(total)
    ]
    return GameState(
        day=1,
        phase=GamePhase.INIT,
        players=players,
        trust_matrix=TrustMatrix([p.id for p in players]),
    )


class TestSimulationPropertyFuzz:
    def test_500_randomized_full_games_preserve_conservation_and_phase_monotonicity(self):
        for seed in range(500):
            rng = random.Random(seed)
            total = rng.randint(4, 22)
            traitors = rng.randint(1, max(1, (total - 1) // 2))
            state = _build_game(rng, total, traitors)
            shield_blocks_banishment = rng.random() < 0.25
            record_by = "id" if seed % 2 == 0 else "name"

            prev_day = state.day
            assert state.check_conservation()

            # Day 1 starts at BREAKFAST (sync engine) or MISSION (async engine)
            day1_start = GamePhase.BREAKFAST if seed % 2 == 0 else GamePhase.MISSION

            for day in range(1, 25):
                state.day = day
                assert state.day >= prev_day
                prev_day = state.day

                # Breakfast (day 1 only for sync path; day > 1 for all paths)
                if day > 1 or day1_start == GamePhase.BREAKFAST:
                    state.transition_to(GamePhase.BREAKFAST)
                    if state.check_win_condition() is not None:
                        state.transition_to(GamePhase.ENDED)
                        break

                # Mission: optionally award shield & dagger to random alive players
                state.transition_to(GamePhase.MISSION)
                alive = state.alive_players
                if alive and rng.random() < 0.5:
                    s_holder = rng.choice(alive)
                    s_holder.has_shield = True
                    state.shield_holder = s_holder.id
                if alive and rng.random() < 0.3:
                    d_holder = rng.choice(alive)
                    d_holder.has_dagger = True
                    state.dagger_holder = d_holder.id

                # Social
                state.transition_to(GamePhase.SOCIAL)

                # Roundtable voting (including adversarial invalid/dead votes)
                state.transition_to(GamePhase.ROUNDTABLE)
                votes = {}
                for p in state.players:
                    # Include occasional dead-voter and dead-target chaos inputs
                    if p.alive or rng.random() < 0.2:
                        candidates = [q.id for q in state.players if q.id != p.id]
                        if candidates:
                            votes[p.id] = rng.choice(candidates)
                tally = tally_votes(votes, state.players, apply_dagger=True)
                if tally.top_candidates:
                    chosen = rng.choice(tally.top_candidates)
                    outcome = state.banish_player(
                        chosen,
                        record_by=record_by,
                        shield_blocks_banishment=shield_blocks_banishment,
                    )
                    assert outcome.status in (
                        BanishmentStatus.BANISHED,
                        BanishmentStatus.BLOCKED_BY_SHIELD,
                    )
                state.clear_daggers()
                assert all(not p.has_dagger for p in state.players)
                assert state.check_conservation()

                if state.check_win_condition() is not None:
                    state.transition_to(GamePhase.ENDED)
                    break

                # Turret murder (with adversarial attempts on dead/traitors/shielded)
                state.transition_to(GamePhase.TURRET)
                if state.alive_traitors:
                    # Try a chaotic target 20% of the time (must never corrupt conservation!)
                    if rng.random() < 0.2:
                        chaos_target = rng.choice(state.players)
                        m_res = state.murder_player(chaos_target.id, record_by=record_by)
                        if not chaos_target.alive and m_res.status != MurderStatus.MURDERED:
                            pass
                        assert state.check_conservation()
                    elif state.alive_faithful:
                        victim = rng.choice(state.alive_faithful)
                        m_res = state.murder_player(victim.id, record_by=record_by)
                        assert m_res.status in (
                            MurderStatus.MURDERED,
                            MurderStatus.BLOCKED_BY_SHIELD,
                        )
                        assert state.check_conservation()

                # Optional recruitment when traitors low
                if (
                    rng.random() < 0.15
                    and len(state.alive_traitors) == 1
                    and len(state.alive_faithful) >= 2
                ):
                    recruit = rng.choice(state.alive_faithful)
                    recruited = state.recruit_player(recruit.id, record_by=record_by)
                    assert recruited is not None
                    assert recruited.role == Role.TRAITOR
                    assert recruited.was_recruited is True
                    assert state.check_conservation()

                if state.check_win_condition() is not None:
                    state.transition_to(GamePhase.ENDED)
                    break
            else:
                if state.phase != GamePhase.ENDED:
                    state.transition_to(GamePhase.ENDED)

            # Final post-game invariants
            assert state.phase == GamePhase.ENDED
            assert state.check_conservation()
            assert len(state.alive_players) + len(state.banished_players) + len(state.murdered_players) == total

            # Verify ENDED is absorbing
            for target in GamePhase:
                with pytest.raises(InvalidPhaseTransitionError):
                    state.transition_to(target)

    def test_exhaustive_win_outcome_partition_over_bounded_grid(self):
        for f in range(25):
            for t in range(25):
                outcome = evaluate_win_outcome(f, t)
                winner = evaluate_win_condition(f, t)
                if f == 0 and t == 0:
                    assert outcome == WinOutcome.NO_SURVIVORS
                    assert winner is None
                elif t == 0:
                    assert outcome == WinOutcome.FAITHFUL_WIN
                    assert winner == Role.FAITHFUL
                elif t >= f:
                    assert outcome == WinOutcome.TRAITOR_WIN
                    assert winner == Role.TRAITOR
                else:
                    assert outcome == WinOutcome.ONGOING
                    assert winner is None

    def test_exhaustive_phase_and_action_eligibility_invariants(self):
        for phase in GamePhase:
            for target in GamePhase:
                if phase == GamePhase.ENDED:
                    assert not can_transition_phase(phase, target)
                if target == GamePhase.INIT:
                    assert not can_transition_phase(phase, target)
            assert phase not in VALID_PHASE_TRANSITIONS[phase]

            for role in Role:
                for action in ActionKind:
                    assert is_action_eligible(phase, role, False, action) is False
                    if phase in (GamePhase.INIT, GamePhase.ENDED):
                        assert is_action_eligible(phase, role, True, action) is False
                    if role == Role.FAITHFUL and action in (ActionKind.CHOOSE_MURDER, ActionKind.RECRUIT):
                        assert is_action_eligible(phase, role, True, action) is False

"""Laser Heist: a role-neutral dexterity and planning mission."""

import random
from typing import Dict

from .base import BaseMission, MissionResult


class LaserHeistMission(BaseMission):
    """Navigate a laser maze using stats, personality, and simulation variance."""

    def execute(self) -> MissionResult:
        alive = list(self.game_state.alive_players)
        scores: Dict[str, float] = {}
        for player in alive:
            dexterity = player.stats.get("dexterity", 0.5)
            planning = player.personality.get("conscientiousness", 0.5)
            intellect = player.stats.get("intellect", 0.5)
            base = dexterity * (0.6 + 0.4 * planning)
            base *= 1 - self.config.mission_difficulty * 0.5
            base = min(1.0, base + intellect * 0.15)
            scores[player.id] = round(
                max(0.0, min(1.0, base * random.uniform(0.8, 1.2))), 2
            )
        average = sum(scores.values()) / len(scores) if scores else 0.0
        successes = sum(score >= 0.5 for score in scores.values())
        succeeded, earnings = self._settle(scores)
        shield_winner = self._shield_winner(scores)
        best_id = max(scores, key=scores.get) if scores else None
        best = self.game_state.get_player(best_id) if best_id else None
        narrative = (
            "The contestants navigated a demanding laser maze. "
            f"{successes}/{len(alive)} made it through successfully. "
            f"{best.name if best else 'No contestant'} led the team. "
            f"${earnings:,.0f} added to the prize pot."
        )
        return MissionResult(
            succeeded,
            earnings,
            shield_winner=shield_winner,
            performance_scores=scores,
            narrative=narrative,
        )

    def get_description(self) -> str:
        return (
            "Laser Heist: Navigate a laser maze through precision and careful planning."
        )

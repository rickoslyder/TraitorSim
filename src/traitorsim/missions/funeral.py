"""The Funeral: a role-neutral memory and social-awareness mission."""

import random
from typing import Dict

from .base import BaseMission, MissionResult


class FuneralMission(BaseMission):
    """Answer questions about prior events using personal capabilities."""

    def execute(self) -> MissionResult:
        alive = list(self.game_state.alive_players)
        scores: Dict[str, float] = {}
        for player in alive:
            intellect = player.stats.get("intellect", 0.5)
            influence = player.stats.get("social_influence", 0.5)
            openness = player.personality.get("openness", 0.5)
            memory = intellect * (0.7 + 0.3 * openness)
            social = influence * openness
            base = (memory * 0.6 + social * 0.4) * (
                1 - self.config.mission_difficulty * 0.4
            )
            scores[player.id] = round(
                max(0.0, min(1.0, base * random.uniform(0.75, 1.25))), 2
            )
        average = sum(scores.values()) / len(scores) if scores else 0.0
        succeeded, earnings = self._settle(scores)
        shield_winner = self._shield_winner(scores)
        best_id = max(scores, key=scores.get) if scores else None
        best = self.game_state.get_player(best_id) if best_id else None
        narrative = (
            "The contestants gathered for a solemn memorial and recalled prior events. "
            f"{sum(score >= 0.5 for score in scores.values())}/{len(alive)} showed keen attention. "
            f"{best.name if best else 'No contestant'} displayed the strongest memory. "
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
        return "The Funeral: Recall game events using memory and attention to detail."

"""Crossbow Challenge: a role-neutral accuracy and preference mission."""

import random
from typing import Dict

from .base import BaseMission, MissionResult


class CrossbowMission(BaseMission):
    """Test accuracy while target choice reflects contestant-safe suspicion."""

    def execute(self) -> MissionResult:
        alive = list(self.game_state.alive_players)
        scores: Dict[str, float] = {}
        selections: Dict[str, str] = {}
        for player in alive:
            dexterity = player.stats.get("dexterity", 0.5)
            agreeableness = player.personality.get("agreeableness", 0.5)
            base = dexterity * (1 - self.config.mission_difficulty * 0.4)
            base = min(1.0, base + (1 - agreeableness) * 0.15)
            selections[player.id] = self._select_target(player, alive)
            scores[player.id] = round(
                max(0.0, min(1.0, base * random.uniform(0.8, 1.2))), 2
            )
        average = sum(scores.values()) / len(scores) if scores else 0.0
        succeeded, earnings = self._settle(scores)
        shield_winner = self._shield_winner(scores)
        counts: Dict[str, int] = {}
        for target_id in selections.values():
            counts[target_id] = counts.get(target_id, 0) + 1
        popular_id = max(counts, key=counts.get) if counts else None
        popular = self.game_state.get_player(popular_id) if popular_id else None
        narrative = (
            "Arrows flew as the contestants took aim. "
            f"{sum(score >= 0.5 for score in scores.values())}/{len(alive)} hit their marks. "
            f"{popular.name if popular else 'No contestant'} was the most popular target. "
            f"${earnings:,.0f} added to the prize pot."
        )
        return MissionResult(
            succeeded,
            earnings,
            shield_winner=shield_winner,
            performance_scores=scores,
            narrative=narrative,
        )

    def _select_target(self, shooter, alive_players) -> str:
        valid = [player for player in alive_players if player.id != shooter.id]
        if not valid:
            return shooter.id
        weights: Dict[str, float] = {}
        for target in valid:
            weight = 0.5
            if self.game_state.trust_matrix is not None:
                weight += (
                    self.game_state.trust_matrix.get_suspicion(shooter.id, target.id)
                    * 0.5
                )
            weight -= target.stats.get("social_influence", 0.5) * 0.2
            if shooter.personality.get("agreeableness", 0.5) > 0.6:
                weight = 0.5 + (weight - 0.5) * 0.5
            weights[target.id] = max(0.1, weight)
        point = random.random() * sum(weights.values())
        cumulative = 0.0
        for target_id, weight in weights.items():
            cumulative += weight
            if point <= cumulative:
                return target_id
        return valid[-1].id

    def get_description(self) -> str:
        return "Crossbow Challenge: Test your aim while choosing another contestant's target."

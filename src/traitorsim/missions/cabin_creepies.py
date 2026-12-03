"""Cabin Creepies: a role-neutral composure mission."""

import random
from typing import Dict

from .base import BaseMission, MissionResult


class CabinCreepiesMission(BaseMission):
    """Face frightening scenarios using personality-driven composure."""

    def execute(self) -> MissionResult:
        alive = list(self.game_state.alive_players)
        scores: Dict[str, float] = {}
        for player in alive:
            composure = 1.0 - player.personality.get("neuroticism", 0.5)
            extraversion = player.personality.get("extraversion", 0.5)
            determination = player.personality.get("conscientiousness", 0.5)
            base = composure * 0.7 + determination * 0.3
            if extraversion > 0.6:
                base *= 1 + extraversion * 0.1
            base *= 1 - self.config.mission_difficulty * 0.3
            scores[player.id] = round(
                max(0.0, min(1.0, base * random.uniform(0.8, 1.2))), 2
            )
        average = sum(scores.values()) / len(scores) if scores else 0.0
        succeeded, earnings = self._settle(scores)
        shield_winner = self._shield_winner(scores)
        ordered = sorted(scores, key=lambda player_id: (scores[player_id], player_id))
        scared = self.game_state.get_player(ordered[0]) if ordered else None
        calm = self.game_state.get_player(ordered[-1]) if ordered else None
        narrative = (
            "The contestants explored a haunted cabin and tested their composure. "
            f"{sum(score >= 0.5 for score in scores.values())}/{len(alive)} kept calm. "
            f"{scared.name if scared else 'Nobody'} was most frightened, while "
            f"{calm.name if calm else 'nobody'} stayed calmest. "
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
        return "Cabin Creepies: Face a haunted cabin and maintain your composure."

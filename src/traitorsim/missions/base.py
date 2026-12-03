"""Base mission class and result dataclass."""

import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from ..core.game_state import ShieldGrantRequest


@dataclass
class MissionResult:
    """Result of a mission execution."""

    success: bool
    earnings: float
    shield_winner: Optional[str] = None
    performance_scores: Dict[str, float] = field(default_factory=dict)
    narrative: str = ""
    # Appended to preserve positional compatibility with the legacy result fields.
    # Mission-specific requests imply no universal acquisition rule.
    shield_grants: List[ShieldGrantRequest] = field(default_factory=list)


class BaseMission(ABC):
    """Abstract base class for all missions."""

    def __init__(self, game_state, config):
        """
        Initialize mission with game state and config.

        Args:
            game_state: Current GameState instance
            config: GameConfig instance
        """
        self.game_state = game_state
        self.config = config

    def _settle(self, scores: Dict[str, float]) -> Tuple[bool, float]:
        """Success flag and earnings from performance (calibrated to the show).

        Most missions succeed and bank most of the available money; a rare flop
        banks nothing. Better play still banks more.
        """
        if not scores:
            return False, 0.0
        average = sum(scores.values()) / len(scores)
        if random.random() < getattr(self.config, "mission_failure_rate", 0.0):
            return False, 0.0
        share = getattr(self.config, "mission_bank_floor", 0.0) + getattr(
            self.config, "mission_bank_slope", 1.0
        ) * average
        share = max(0.0, min(1.0, share))
        return True, self.config.mission_base_reward * share

    def _shield_winner(self, scores: Dict[str, float]) -> Optional[str]:
        """Top performer may win the day's Shield (role-neutral, smallest-ID tie)."""
        if not getattr(self.config, "enable_shields", False) or not scores:
            return None
        if random.random() >= getattr(self.config, "mission_shield_rate", 1.0):
            return None
        return min(scores, key=lambda player_id: (-scores[player_id], player_id))

    @abstractmethod
    def execute(self) -> MissionResult:
        """
        Execute the mission and return results.

        Returns:
            MissionResult with success status, earnings, and performance data
        """
        pass

    @abstractmethod
    def get_description(self) -> str:
        """
        Get mission description for agents.

        Returns:
            String description of the mission objective
        """
        pass

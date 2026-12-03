"""Missions v1 calibration: show-like success, pot share and Shield rate."""

import random
import statistics

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import Role
from src.traitorsim.core.game_state import GameState, Player
from src.traitorsim.missions.cabin_creepies import CabinCreepiesMission
from src.traitorsim.missions.crossbow import CrossbowMission
from src.traitorsim.missions.funeral import FuneralMission
from src.traitorsim.missions.laser_heist import LaserHeistMission
from src.traitorsim.missions.skill_check import SkillCheckMission

ALL = [SkillCheckMission, LaserHeistMission, CrossbowMission, FuneralMission, CabinCreepiesMission]


def _state(n=16, seed=0):
    rng = random.Random(seed)
    state = GameState(day=2)
    roles = [Role.TRAITOR] * 3 + [Role.FAITHFUL] * (n - 3)
    for i, role in enumerate(roles):
        p = Player(f"p{i:02d}", f"P{i}", role)
        p.stats = {k: rng.uniform(0.3, 0.8) for k in ("intellect", "dexterity", "social_influence")}
        p.personality = {
            k: rng.uniform(0.2, 0.8)
            for k in ("openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism")
        }
        state.players.append(p)
    return state


def _run(n=400):
    random.seed(1234)
    cfg = GameConfig()
    results = []
    for i in range(n):
        mission = ALL[i % len(ALL)](_state(seed=i), cfg)
        results.append(mission.execute())
    return cfg, results


def test_pot_share_and_success_match_show():
    cfg, results = _run()
    shares = [r.earnings / cfg.mission_base_reward for r in results]
    assert 0.70 <= statistics.median(shares) <= 0.95
    assert sum(r.earnings == 0 for r in results) / len(results) < 0.10
    assert sum(r.success for r in results) / len(results) >= 0.90


@pytest.mark.parametrize("mission_cls", ALL)
def test_every_mission_type_can_award_a_shield(mission_cls):
    random.seed(7)
    cfg = GameConfig()
    won = sum(mission_cls(_state(seed=i), cfg).execute().shield_winner is not None for i in range(200))
    assert 0.35 <= won / 200 <= 0.70


def test_better_play_banks_more():
    cfg = GameConfig(mission_failure_rate=0.0)
    m = SkillCheckMission(_state(), cfg)
    low_ok, low = m._settle({"a": 0.2, "b": 0.2})
    high_ok, high = m._settle({"a": 0.5, "b": 0.5})
    assert low_ok and high_ok and high > low


def test_flop_banks_nothing():
    cfg = GameConfig(mission_failure_rate=1.0)
    ok, earned = SkillCheckMission(_state(), cfg)._settle({"a": 0.9})
    assert not ok and earned == 0


def test_no_shield_when_disabled():
    cfg = GameConfig(enable_shields=False, mission_shield_rate=1.0)
    assert LaserHeistMission(_state(), cfg).execute().shield_winner is None

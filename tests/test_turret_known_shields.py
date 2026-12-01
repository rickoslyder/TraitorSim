"""Turret sees only Shields the Traitor team actually knows about."""

from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_state import (
    GameState,
    Player,
    ShieldGrantRequest,
    ShieldVisibility,
    TrustMatrix,
    apply_shield_disclosure,
    turret_known_shield_holders,
)


def _state(visibility):
    state = GameState(day=2, phase=GamePhase.MISSION)
    state.players = [
        Player("p01", "Ada", Role.TRAITOR),
        Player("p02", "Bo", Role.TRAITOR),
        Player("p03", "Cy", Role.FAITHFUL),
        Player("p04", "Di", Role.FAITHFUL),
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    [grant] = state.apply_shield_grants(
        [ShieldGrantRequest("p03", 2, visibility)],
        awarded_day=2,
        maximum_holders=1,
        enabled=True,
    )
    return state, grant


def test_secret_shield_unknown_to_turret():
    state, _ = _state(ShieldVisibility.PRIVATE)
    assert turret_known_shield_holders(state, "p01") == []


def test_public_shield_known():
    state, _ = _state(ShieldVisibility.PUBLIC)
    [item] = turret_known_shield_holders(state, "p01")
    assert item["id"] == "p03" and item["public"] is True


def test_shield_told_to_teammate_is_shared_at_turret():
    state, grant = _state(ShieldVisibility.PRIVATE)
    apply_shield_disclosure(state, grant.grant_id, "tell", ["p02"])
    [item] = turret_known_shield_holders(state, "p01")
    assert item["id"] == "p03" and item["public"] is False


def test_shield_told_to_faithful_not_at_turret():
    state, grant = _state(ShieldVisibility.PRIVATE)
    apply_shield_disclosure(state, grant.grant_id, "tell", ["p04"])
    assert turret_known_shield_holders(state, "p01") == []

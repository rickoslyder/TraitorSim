"""mission_completed: public mission record in the canonical event log."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    GameState,
    Player,
    ShieldGrantRequest,
    ShieldVisibility,
    TrustMatrix,
)
from src.traitorsim.events import EventBus, EventType
from src.traitorsim.events.replay import (
    ReplayValidationError,
    capture_knowledge_snapshot,
    project_replay,
    _validate_public_payload,
)


def _state() -> GameState:
    state = GameState(day=2, phase=GamePhase.BREAKFAST)
    state.players = [
        Player("p01", "Ada", Role.TRAITOR),
        Player("p02", "Ben", Role.FAITHFUL),
        Player("p03", "Cy", Role.FAITHFUL),
        Player("p04", "Di", Role.FAITHFUL),
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    return state


def _engine(tmp_path: Path, state: GameState, grants) -> GameEngineAsync:
    engine = GameEngineAsync(
        GameConfig(
            total_players=len(state.players),
            num_traitors=1,
            enable_event_log=True,
            voice_mode="disabled",
            gemini_api_key=None,
            anthropic_api_key=None,
        )
    )
    engine.game_state = state
    engine.player_agents = {}
    engine.event_bus = EventBus("game_mission_evt", tmp_path)
    engine.logger = MagicMock()
    engine.gm = SimpleNamespace(
        describe_mission_async=AsyncMock(return_value="mission"),
        announce_mission_result_async=AsyncMock(return_value="result"),
    )
    engine._parallel_reflection_async = AsyncMock()
    engine._shields_enabled = lambda: True

    class FakeMission:
        def __init__(self, *_):
            pass

        def execute(self):
            return SimpleNamespace(
                earnings=1500.0,
                performance_scores={"p01": 0.9, "p02": 0.4, "p03": 0.7, "p04": 0.6},
                shield_grants=grants,
                shield_winner=None,
            )

    return engine, FakeMission


def _grant(holder, visibility):
    return ShieldGrantRequest(
        holder_id=holder, designated_murder_day=2, visibility=visibility
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "visibility,expected",
    [(ShieldVisibility.PUBLIC, ["p03"]), (ShieldVisibility.PRIVATE, [])],
)
async def test_mission_emits_public_record_without_private_shields(
    tmp_path, monkeypatch, visibility, expected
):
    import src.traitorsim.core.game_engine_async as mod

    state = _state()
    engine, fake = _engine(tmp_path, state, [_grant("p03", visibility)])
    monkeypatch.setattr(mod, "MISSION_TYPES", [fake])
    monkeypatch.setattr(mod, "MISSION_NAMES", {fake: "Fake Heist"})
    monkeypatch.setattr(engine, "_apply_director_seer_policy", lambda: None)

    await engine._run_mission_phase_async()

    records = [
        r for r in engine.event_bus.read_canonical() if r["type"] == "mission_completed"
    ]
    assert len(records) == 1
    payload = records[0]["public_payload"]
    assert payload == {
        "mission_name": "Fake Heist",
        "succeeded": True,
        "earnings": 1500.0,
        "prize_pot": float(state.prize_pot),
        "participant_ids": ["p01", "p02", "p03", "p04"],
        "public_shield_holder_ids": expected,
    }
    assert "role" not in str(payload)
    public = [e for e in project_replay(engine.event_bus.read_canonical(), mode="public")
              if e["type"] == "mission_completed"]
    assert public[0]["payload"] == payload


def test_event_type_exists():
    assert EventType.MISSION_COMPLETED.value == "mission_completed"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(earnings=-1),
        lambda p: p.update(succeeded="yes"),
        lambda p: p.update(extra=1),
        lambda p: p.update(public_shield_holder_ids=["p09"]),
        lambda p: p.update(participant_ids=["p01", "p01"]),
    ],
)
def test_mission_completed_schema_is_closed(mutate):
    state = _state()
    knowledge = capture_knowledge_snapshot(state)
    payload = {
        "mission_name": "Fake Heist",
        "succeeded": True,
        "earnings": 1500.0,
        "prize_pot": 1500.0,
        "participant_ids": ["p01", "p02"],
        "public_shield_holder_ids": ["p02"],
    }
    _validate_public_payload(dict(payload), knowledge, "mission_completed", 2, "mission")
    mutate(payload)
    with pytest.raises(ReplayValidationError):
        _validate_public_payload(payload, knowledge, "mission_completed", 2, "mission")

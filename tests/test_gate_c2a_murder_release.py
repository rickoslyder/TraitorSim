"""Gate C2a: murder mechanics stay private until the Breakfast reveal."""

import json

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    GameState,
    Player,
    ShieldGrantRequest,
    ShieldVisibility,
)
from src.traitorsim.events import EventBus, EventType


class FakeAgent:
    def __init__(self, player, *, murder=None, recruitment=None):
        self.player = player
        self.murder = murder
        self.recruitment = recruitment
        self.tool_context = {}
        self.last_murder_reasoning = "bounded reason"

    async def choose_murder_victim_async(self, **_kwargs):
        return self.murder

    async def decide_recruitment_async(self, mode, directive_id, night):
        return {
            "directive_id": directive_id,
            "mode": mode,
            "decision": self.recruitment,
            "reasoning": "bounded decision",
        }


class FakeGM:
    def __init__(self):
        self.calls = []

    async def announce_murder_async(self, name, day):
        self.calls.append((name, day))
        return f"Breakfast reveals {name}."


def make_engine(tmp_path, *, ultimatum=False, shield=False):
    state = GameState(day=4)
    state.players = [
        Player("traitor", "Alex", Role.TRAITOR),
        Player("victim", "Tara", Role.FAITHFUL),
        Player("other", "Oli", Role.FAITHFUL),
    ]
    bus = EventBus("gate_c2a", tmp_path)
    engine = GameEngineAsync(
        GameConfig(
            total_players=3,
            num_traitors=1,
            enable_event_log=False,
            enable_death_list=False,
            enable_recruitment=ultimatum,
            voice_mode="disabled",
        ),
        event_bus=bus,
    )
    engine.game_state = state
    engine.gm = FakeGM()  # type: ignore[assignment]
    engine.player_agents = {  # type: ignore[assignment]
        "traitor": FakeAgent(state.get_player("traitor"), murder="victim"),
        "victim": FakeAgent(
            state.get_player("victim"), recruitment=False if ultimatum else None
        ),
        "other": FakeAgent(state.get_player("other")),
    }

    async def no_reflection(events):
        return None

    engine._parallel_reflection_async = no_reflection  # type: ignore[assignment]
    if shield:
        state.apply_shield_grants(
            [
                ShieldGrantRequest(
                    holder_id="victim",
                    designated_murder_day=state.day,
                    visibility=ShieldVisibility.PRIVATE,
                )
            ],
            awarded_day=state.day,
            maximum_holders=3,
        )
    if ultimatum:
        engine.schedule_recruitment_directive(
            night=state.day,
            mode="sole_traitor_ultimatum",
            target_player_id="victim",
        )
    return engine, bus


def murder_records(bus):
    return [
        record
        for record in bus.read_canonical()
        if record["type"] == EventType.PLAYER_MURDERED.value
    ]


@pytest.mark.asyncio
async def test_ordinary_murder_is_not_public_or_canonical_in_turret(tmp_path):
    engine, bus = make_engine(tmp_path)
    await engine._run_turret_phase_async()
    assert engine.game_state.phase is GamePhase.TURRET
    assert murder_records(bus) == []
    assert "player_murdered" not in bus.events_path.read_text()
    assert engine.game_state.pending_murder_reveal_player_id == "victim"


@pytest.mark.asyncio
async def test_ultimatum_decline_murder_is_not_public_or_canonical_in_turret(tmp_path):
    engine, bus = make_engine(tmp_path, ultimatum=True)
    await engine._run_turret_phase_async()
    assert engine.game_state.phase is GamePhase.TURRET
    assert murder_records(bus) == []
    assert "player_murdered" not in bus.events_path.read_text()
    assert engine.game_state.pending_murder_reveal_player_id == "victim"


@pytest.mark.asyncio
@pytest.mark.parametrize("ultimatum", [False, True])
async def test_breakfast_phase_change_precedes_exactly_one_role_free_reveal(
    tmp_path, ultimatum
):
    engine, bus = make_engine(tmp_path, ultimatum=ultimatum)
    await engine._run_turret_phase_async()
    await engine._run_breakfast_phase_async()

    records = bus.read_canonical()
    reveal = murder_records(bus)
    assert len(reveal) == 1
    assert reveal[0]["day"] == 4
    assert reveal[0]["phase"] == "breakfast"
    assert reveal[0]["public_payload"] == {
        "player_id": "victim",
        "player_name": "Tara",
    }
    assert "role" not in reveal[0]["public_payload"]
    reveal_index = records.index(reveal[0])
    assert records[reveal_index - 1]["type"] == EventType.PHASE_CHANGED.value
    assert records[reveal_index - 1]["public_payload"] == {"phase": "breakfast"}
    assert engine.gm.calls == [("Tara", 4)]
    assert engine.game_state.pending_murder_reveal_player_id is None
    assert engine.game_state.last_murder_victim is None


@pytest.mark.asyncio
@pytest.mark.parametrize("ultimatum", [False, True])
async def test_shield_and_no_murder_paths_clear_pending_and_stale_name(
    tmp_path, ultimatum
):
    engine, bus = make_engine(tmp_path, ultimatum=ultimatum, shield=True)
    engine.game_state.pending_murder_reveal_player_id = "other"
    engine.game_state.last_murder_victim = "stale"
    await engine._run_turret_phase_async()
    await engine._run_breakfast_phase_async()

    assert engine.game_state.get_player("victim").alive
    assert engine.game_state.pending_murder_reveal_player_id is None
    assert engine.game_state.last_murder_victim is None
    assert murder_records(bus) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pending_id,name,alive",
    [("unknown", "Tara", False), ("victim", "wrong", False), ("victim", "Tara", True)],
)
async def test_malformed_pending_state_fails_closed_without_name_guessing(
    tmp_path, pending_id, name, alive
):
    engine, bus = make_engine(tmp_path)
    engine.game_state.get_player("victim").alive = alive
    engine.game_state.pending_murder_reveal_player_id = pending_id
    engine.game_state.last_murder_victim = name
    await engine._run_breakfast_phase_async()

    assert murder_records(bus) == []
    assert engine.gm.calls == []
    assert engine.game_state.pending_murder_reveal_player_id is None
    assert engine.game_state.last_murder_victim is None
    assert "victim" not in engine.game_state.publicly_revealed_role_ids


@pytest.mark.asyncio
async def test_duplicate_roster_id_is_rejected_without_inference(tmp_path):
    engine, bus = make_engine(tmp_path)
    engine.game_state.get_player("victim").alive = False
    engine.game_state.players.append(
        Player("victim", "Other Tara", Role.FAITHFUL, False)
    )
    engine.game_state.pending_murder_reveal_player_id = "victim"
    engine.game_state.last_murder_victim = "Tara"
    await engine._run_breakfast_phase_async()
    assert murder_records(bus) == []
    assert engine.gm.calls == []


@pytest.mark.asyncio
async def test_breakfast_reentry_recovers_public_append_without_duplicate_canonical(
    tmp_path, monkeypatch
):
    engine, bus = make_engine(tmp_path)
    await engine._run_turret_phase_async()

    from src.traitorsim.events import bus as bus_module

    original_append = bus_module._append
    failed = False

    def fail_reveal_public(path, data, mode):
        nonlocal failed
        if (
            path == bus.events_path
            and b'"type":"player_murdered"' in data
            and not failed
        ):
            failed = True
            raise OSError("canonical-only sentinel")
        return original_append(path, data, mode)

    monkeypatch.setattr(bus_module, "_append", fail_reveal_public)
    await engine._run_breakfast_phase_async()
    assert len(murder_records(bus)) == 1
    assert engine.game_state.pending_murder_reveal_player_id == "victim"

    monkeypatch.setattr(bus_module, "_append", original_append)
    await engine._run_breakfast_phase_async()
    await engine._run_breakfast_phase_async()
    assert len(murder_records(bus)) == 1
    public = [
        event
        for event in EventBus.read_events(bus.session_dir)
        if event.type is EventType.PLAYER_MURDERED
    ]
    assert len(public) == 1
    assert engine.game_state.pending_murder_reveal_player_id is None
    reopened = EventBus(bus.session_id, tmp_path)
    assert len(murder_records(reopened)) == 1


@pytest.mark.asyncio
async def test_pending_id_never_enters_projection_replay_host_snapshot_or_export(
    tmp_path,
):
    engine, bus = make_engine(tmp_path)
    await engine._run_turret_phase_async()
    state = engine.game_state
    assert state.pending_murder_reveal_player_id == "victim"

    engine._emit_event(EventType.PHASE_CHANGED, {"phase": "turret"})
    artifacts = [
        bus.snapshot_path.read_text(),
        bus.host_snapshot_path.read_text(),
        json.dumps(bus.read_canonical()),
        json.dumps(state.to_export_dict()),
    ]
    assert all("pending_murder_reveal" not in artifact for artifact in artifacts)

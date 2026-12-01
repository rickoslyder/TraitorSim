"""Focused RED/GREEN tests for canonical roundtable_statement replay events."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix
from src.traitorsim.events import EventBus, EventType
from src.traitorsim.events.replay import (
    ReplayValidationError,
    capture_knowledge_snapshot,
    make_record,
    project_replay,
)


class FakePublicAgent:
    def __init__(self, player, subject_id, text, response_ids=None):
        self.player = player
        self.subject_id = subject_id
        self.text = text
        self.response_ids = list(response_ids or [])
        self.tool_context = {}

    async def make_public_roundtable_statement_async(
        self, stage, public_transcript, accusation_statement_ids=None
    ):
        return {
            "subject_player_id": self.subject_id,
            "text": self.text,
            "responds_to_statement_ids": list(
                self.response_ids
                if self.response_ids
                else (accusation_statement_ids or [])
            ),
        }


def _state() -> GameState:
    state = GameState(day=2, phase=GamePhase.ROUNDTABLE)
    state.players = [
        Player("p01", "Ada", Role.TRAITOR),
        Player("p02", "Ben", Role.FAITHFUL),
        Player("p03", "Cy", Role.FAITHFUL),
    ]
    state.trust_matrix = TrustMatrix([player.id for player in state.players])
    return state


def _engine(tmp_path: Path, state: GameState, agents) -> GameEngineAsync:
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
    engine.player_agents = {agent.player.id: agent for agent in agents}
    engine.event_bus = EventBus("game_rt_stmt", tmp_path)
    engine.logger = MagicMock()
    return engine


def test_event_type_roundtable_statement_exists():
    assert EventType.ROUNDTABLE_STATEMENT.value == "roundtable_statement"


@pytest.mark.asyncio
async def test_request_public_statement_emits_canonical_roundtable_event(tmp_path):
    state = _state()
    agent = FakePublicAgent(state.get_player("p01"), "p02", "Ben's story shifted.")
    engine = _engine(tmp_path, state, [agent])

    statement = await engine._request_public_statement(
        state.get_player("p01"), "accusation", [], []
    )

    records = engine.event_bus.read_canonical()
    assert len(records) == 1
    record = records[0]
    assert record["type"] == "roundtable_statement"
    assert record["day"] == 2
    assert record["phase"] == GamePhase.ROUNDTABLE.value
    payload = record["public_payload"]
    assert payload == {
        "statement_id": statement["statement_id"],
        "stage": "accusation",
        "speaker_id": "p01",
        "speaker_name": "Ada",
        "subject_id": "p02",
        "subject_name": "Ben",
        "text": "Ben's story shifted.",
        "responds_to_statement_ids": [],
    }
    assert "role" not in payload
    assert "prompt" not in payload
    public_stream = project_replay(records, mode="public")
    assert public_stream[0]["type"] == "roundtable_statement"
    assert public_stream[0]["payload"] == payload


@pytest.mark.asyncio
async def test_defence_statement_emits_with_response_links(tmp_path):
    state = _state()
    accusation_ids = ["roundtable-day-2-statement-001"]
    agent = FakePublicAgent(
        state.get_player("p02"),
        "p02",
        "I answered consistently.",
        response_ids=accusation_ids,
    )
    engine = _engine(tmp_path, state, [agent])

    statement = await engine._request_public_statement(
        state.get_player("p02"), "defence", [], accusation_ids
    )

    payload = engine.event_bus.read_canonical()[0]["public_payload"]
    assert payload["stage"] == "defence"
    assert payload["speaker_id"] == "p02"
    assert payload["subject_id"] == "p02"
    assert payload["responds_to_statement_ids"] == accusation_ids
    assert payload["statement_id"] == statement["statement_id"]


def test_roundtable_statement_payload_is_schema_closed(tmp_path):
    state = _state()
    knowledge = capture_knowledge_snapshot(state)
    good = {
        "statement_id": "roundtable-day-2-statement-001",
        "stage": "accusation",
        "speaker_id": "p01",
        "speaker_name": "Ada",
        "subject_id": "p02",
        "subject_name": "Ben",
        "text": "Public concern only.",
        "responds_to_statement_ids": [],
    }
    def _record(payload):
        return make_record(
            session_id="game_rt_schema",
            sequence=1,
            day=2,
            phase="round_table",
            ordinal=1,
            event_type="roundtable_statement",
            public_payload=payload,
            overlays=None,
            knowledge=knowledge,
            previous_hash="0" * 64,
        )

    _record(good)

    with pytest.raises(ReplayValidationError):
        _record({**good, "role": "traitor"})

    with pytest.raises(ReplayValidationError):
        _record({**good, "speaker_name": "NotAda"})

    with pytest.raises(ReplayValidationError):
        _record({**good, "stage": "private_deliberation"})

    with pytest.raises(ReplayValidationError):
        _record({**good, "text": "x" * 1201})

    with pytest.raises(ReplayValidationError):
        _record({**good, "text": " leading whitespace"})

    with pytest.raises(ReplayValidationError):
        _record({**good, "text": "control\x00character"})


@pytest.mark.asyncio
async def test_request_public_statement_rejects_control_text_and_emits_fallback(
    tmp_path,
):
    """Control-bearing candidates fall back; emitted canonical event still validates."""
    state = _state()
    agent = FakePublicAgent(
        state.get_player("p01"), "p02", "Ben shifted.\nAnd more with a tab\there."
    )
    engine = _engine(tmp_path, state, [agent])

    statement = await engine._request_public_statement(
        state.get_player("p01"), "accusation", [], []
    )

    assert "\n" not in statement["text"]
    assert "\t" not in statement["text"]
    assert "\x7f" not in statement["text"]
    assert statement["text"].strip() == statement["text"]
    assert 0 < len(statement["text"]) <= 500
    assert not any(ord(ch) < 32 or ord(ch) == 127 for ch in statement["text"])

    records = engine.event_bus.read_canonical()
    assert len(records) == 1
    record = records[0]
    assert record["type"] == "roundtable_statement"
    payload = record["public_payload"]
    assert payload["text"] == statement["text"]
    assert payload["speaker_id"] == "p01"
    assert payload["subject_id"] == statement["subject_id"]
    # Round-trip through replay validation / public projection.
    public_stream = project_replay(records, mode="public")
    assert public_stream[0]["type"] == "roundtable_statement"
    assert public_stream[0]["payload"]["text"] == statement["text"]


@pytest.mark.asyncio
async def test_request_public_statement_rejects_del_control_candidate(tmp_path):
    state = _state()
    agent = FakePublicAgent(state.get_player("p01"), "p02", "hidden\x7fmarker")
    engine = _engine(tmp_path, state, [agent])

    statement = await engine._request_public_statement(
        state.get_player("p01"), "accusation", [], []
    )

    assert "\x7f" not in statement["text"]
    record = engine.event_bus.read_canonical()[0]
    assert record["type"] == "roundtable_statement"
    project_replay(engine.event_bus.read_canonical(), mode="public")

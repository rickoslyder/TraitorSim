"""GM narration via the agy CLI (Google AI plan), API key fallback."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.traitorsim.agents import game_master_interactions as gmi
from src.traitorsim.agents import gm_agy_transport as gat
from src.traitorsim.agents.game_master_interactions import GameMasterInteractions
from src.traitorsim.core.game_state import GameState


def _ok(text, cid="conv-1"):
    return 0, json.dumps(
        {
            "conversation_id": cid,
            "status": "SUCCESS",
            "response": text + "\n",
            "usage": {"input_tokens": 100, "output_tokens": 9, "thinking_tokens": 3, "cache_read_tokens": 50},
        }
    ).encode(), b""


class _Runner:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    async def __call__(self, argv, cwd, timeout):
        self.calls.append(argv)
        item = self.results.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _narrator(runner, rows=None, bible="BIBLE-TEXT"):
    return gat.AgyNarrator(
        "/bin/agy",
        "gemini-4-hydrogen-medium",
        lambda: "SYSTEM-INSTRUCTION",
        world_bible_text=bible,
        runner=runner,
        usage_recorder=(rows.append if rows is not None else None),
    )


def test_first_turn_carries_system_and_bible_then_continues_conversation():
    runner = _Runner([_ok("Welcome."), _ok("Night falls.")])
    rows = []
    narrator = _narrator(runner, rows)
    assert asyncio.run(narrator.send("open the game")) == "Welcome."
    assert asyncio.run(narrator.send("night")) == "Night falls."
    first, second = runner.calls
    prompt = first[first.index("-p") + 1]
    assert "SYSTEM-INSTRUCTION" in prompt and "BIBLE-TEXT" in prompt and prompt.endswith("open the game")
    assert "--conversation" not in first
    assert second[second.index("-p") + 1] == "night"
    assert second[second.index("--conversation") + 1] == "conv-1"
    assert rows[0]["backend"] == "agy" and rows[0]["input"] == 100 and rows[0]["cached"] == 50


@pytest.mark.parametrize(
    "result",
    [
        (1, b"", b"boom"),
        (0, json.dumps({"status": "ERROR", "response": ""}).encode(), b""),
        (0, b"not json", b""),
        OSError("no agy"),
    ],
)
def test_failures_return_empty_and_count(result):
    narrator = _narrator(_Runner([result]))
    assert asyncio.run(narrator.send("x")) == ""
    assert narrator.failures == 1 and narrator.available


def test_gives_up_after_repeated_failures():
    narrator = _narrator(_Runner([(1, b"", b"")] * gat.AGY_MAX_CONSECUTIVE_FAILURES))
    for _ in range(gat.AGY_MAX_CONSECUTIVE_FAILURES):
        asyncio.run(narrator.send("x"))
    assert not narrator.available
    assert asyncio.run(narrator.send("x")) == ""


def test_model_mapping(monkeypatch):
    monkeypatch.delenv("TRAITORSIM_GM_AGY_MODEL", raising=False)
    assert gat.agy_model_for("gemini-4-hydrogen", None) == "gemini-4-hydrogen-medium"
    assert gat.agy_model_for("gemini-4-hydrogen", "high") == "gemini-4-hydrogen-high"
    assert gat.agy_model_for("gemini-4-hydrogen-low", "high") == "gemini-4-hydrogen-low"
    monkeypatch.setenv("TRAITORSIM_GM_AGY_MODEL", "gemini-4-neon-high")
    assert gat.agy_model_for("gemini-4-hydrogen", None) == "gemini-4-neon-high"


def test_backend_selection(monkeypatch, tmp_path):
    fake = tmp_path / "agy"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("TRAITORSIM_GM_BACKEND", "api")
    monkeypatch.setenv("TRAITORSIM_GM_AGY_BIN", str(fake))
    assert gat.resolve_agy_binary() is None
    monkeypatch.setenv("TRAITORSIM_GM_BACKEND", "agy")
    assert gat.resolve_agy_binary() == str(fake)


def _gm(monkeypatch, tmp_path, *, api_key):
    fake = tmp_path / "agy"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("TRAITORSIM_GM_BACKEND", "agy")
    monkeypatch.setenv("TRAITORSIM_GM_AGY_BIN", str(fake))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    client = MagicMock()
    client.files.upload.return_value = SimpleNamespace(name="files/b", uri="files/b")
    client.interactions.create.return_value = SimpleNamespace(id="i-1", output_text="From the API.", usage=None)
    monkeypatch.setattr(gmi, "genai", SimpleNamespace(Client=MagicMock(return_value=client)))
    bible = tmp_path / "WORLD_BIBLE.md"
    bible.write_text("# bible\n", encoding="utf-8")
    gm = GameMasterInteractions(GameState(), api_key=api_key, world_bible_path=str(bible))
    return gm, client


def test_gm_prefers_agy_and_skips_api(monkeypatch, tmp_path):
    gm, client = _gm(monkeypatch, tmp_path, api_key="k")
    gm.agy._runner = _Runner([_ok("From agy.")])
    assert asyncio.run(gm._send_message_async("hi")) == "From agy."
    client.interactions.create.assert_not_called()


def test_gm_falls_back_to_api_key_when_agy_fails(monkeypatch, tmp_path):
    gm, client = _gm(monkeypatch, tmp_path, api_key="k")
    gm.agy._runner = _Runner([(1, b"", b"")])
    assert asyncio.run(gm._send_message_async("hi")) == "From the API."
    client.interactions.create.assert_called_once()


def test_gm_without_api_key_still_narrates_through_agy(monkeypatch, tmp_path):
    gm, _client = _gm(monkeypatch, tmp_path, api_key=None)
    assert gm.client is None and gm.has_llm
    gm.agy._runner = _Runner([_ok("Welcome, all.")])
    assert asyncio.run(gm.announce_game_start_async(["A", "B"], ["A"], ["B"])) == "Welcome, all."

"""P2b: season casting, non-fatal brand-leak validation, spatial canon staging.

All offline: no provider is ever called (no GEMINI key, mock clients only).
"""

from __future__ import annotations

import json
import logging
import random
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.traitorsim.agents import game_master_interactions as gmi
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import FinaleStatus, GameState, Player
from src.traitorsim.core.rulesets import resolve_ruleset
from src.traitorsim.events import EventBus, WorldProjection, build_projection_from_state
from src.traitorsim.world import casting as casting_mod
from src.traitorsim.world.bible import compose_gm_bible, compose_player_brief, load_overlay
from src.traitorsim.world.brand_leaks import check_personas, check_text
from src.traitorsim.world.casting import CastingError, persona_fit, select_cast, validate_casting
from src.traitorsim.world.staging import (
    STAGING_ROOM_IDS,
    StagingError,
    fire_stations,
    validate_staging,
    world_staging_projection,
)

ROOT = Path(__file__).resolve().parents[1]
SEASONS = ("uk_s3", "uk_s4", "uk_celebrity_s2", "ie_s2", "us_s5_new_blood")
LIBRARY = json.loads((ROOT / "data/personas/library/personas.json").read_text(encoding="utf-8"))


def _config(ruleset_id: str, **kwargs) -> GameConfig:
    if ruleset_id == "uk_s3":
        return GameConfig(enable_event_log=False, voice_mode="disabled", **kwargs)
    return GameConfig.from_ruleset(ruleset_id, enable_event_log=False, voice_mode="disabled", **kwargs)


def _persona(name, *, location="London", occupation="teacher", archetype="prodigy", backstory=""):
    return {
        "skeleton_id": name,
        "name": name,
        "archetype": archetype,
        "demographics": {"location": location, "occupation": occupation},
        "backstory": backstory,
    }


# --- (5) spatial canon: overlay staging, GM bible, projection ---------------


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_every_overlay_ships_valid_staging_and_casting(ruleset_id) -> None:
    active = resolve_ruleset(ruleset_id)
    overlay = load_overlay(active)
    staging = validate_staging(overlay["staging"], ruleset_id)
    assert sorted(r["location_id"] for r in staging["rooms"]) == sorted(STAGING_ROOM_IDS)
    assert any("show-canon-v2" in s for s in staging["sources"])
    assert validate_casting(overlay["casting"], active)["edition"] == active.identity["edition"]


def test_staging_differs_by_season_and_is_in_the_gm_bible() -> None:
    fire = {rid: load_overlay(resolve_ruleset(rid))["staging"]["fire"]["layout_id"] for rid in SEASONS}
    assert fire["uk_s3"] == fire["uk_s4"] == fire["uk_celebrity_s2"] == "seated_fire_circle"
    assert fire["us_s5_new_blood"] == "standing_platform_arc"
    assert fire["ie_s2"] == "manor_brazier_arc"
    for rid in SEASONS:
        active = resolve_ruleset(rid)
        text = compose_gm_bible(active).text
        entry = active.mechanics["finale"]["entry_count"]
        assert "### Season Staging (spatial canon)" in text
        assert f"`{fire[rid]}` with {entry} stations" in text
    assert "Boyne" in compose_gm_bible(resolve_ruleset("ie_s2")).text


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_player_brief_carries_no_staging_entry_count(ruleset_id) -> None:
    # The finale entry count is host-only; the player brief never gains it.
    brief = compose_player_brief(resolve_ruleset(ruleset_id))
    assert "Season Staging" not in brief and "stations" not in brief


@pytest.mark.parametrize("layout", ["seated_fire_circle", "standing_platform_arc", "manor_brazier_arc"])
@pytest.mark.parametrize("count", [3, 4, 5])
def test_fire_stations_match_the_finalist_count(layout, count) -> None:
    stations = fire_stations(layout, count)
    assert [s["index"] for s in stations] == list(range(count))
    points = {(s["x"], s["y"]) for s in stations}
    assert len(points) == count  # distinct seats, never a reused four-seat layout
    for s in stations:
        assert abs((s["x"] ** 2 + s["y"] ** 2) - 1.0) < 1e-2
        # Nobody stands on the host's position at (0, -1).
        assert (s["x"], s["y"]) != (0.0, -1.0)


def test_fire_station_layouts_differ_for_three_four_and_five() -> None:
    for layout in ("seated_fire_circle", "manor_brazier_arc"):
        layouts = [tuple((s["x"], s["y"]) for s in fire_stations(layout, n)) for n in (3, 4, 5)]
        assert len(set(layouts)) == 3


def test_fire_station_validation_fails_closed() -> None:
    with pytest.raises(StagingError):
        fire_stations("pedestal_field", 4)
    with pytest.raises(StagingError):
        fire_stations("seated_fire_circle", 0)
    with pytest.raises(StagingError):
        validate_staging({"rooms": [], "fire": {}, "sources": []}, "x")


def _finale_state(entry: int) -> GameState:
    state = GameState(day=12)
    state.players = [
        Player(id=f"p{i}", name=f"P{i}", role=Role.TRAITOR if i == 0 else Role.FAITHFUL)
        for i in range(entry + 2)
    ]
    state.players[-1].alive = False
    state.players[-2].alive = False
    return state


@pytest.mark.parametrize(
    "ruleset_id, entry", [("uk_s3", 4), ("ie_s2", 3), ("uk_celebrity_s2", 5), ("us_s5_new_blood", 5)]
)
def test_projection_world_block_and_fire_stations(ruleset_id, entry) -> None:
    active = resolve_ruleset(ruleset_id)
    assert active.mechanics["finale"]["entry_count"] == entry
    overlay = load_overlay(active)
    state = _finale_state(entry)

    before = build_projection_from_state(state, "s", ruleset=active.world_projection_fields(), overlay=overlay)
    assert before.world.location_name == overlay["location"]["name"]
    assert before.world.fire.layout_id == overlay["staging"]["fire"]["layout_id"]
    # Before the finale nothing depends on the host-only entry count.
    assert before.world.fire.stations is None
    assert all(p.fire_station_index is None for p in before.players)

    state.finale.status = FinaleStatus.ACTIVE
    state.finale.initial_roster_ids = [f"p{i}" for i in range(entry)]
    during = build_projection_from_state(state, "s", ruleset=active.world_projection_fields(), overlay=overlay)
    assert len(during.world.fire.stations) == entry
    assert [p.fire_station_index for p in during.players] == list(range(entry)) + [None, None]
    # Round-trips through the v1 snapshot model (what the bus writes).
    restored = WorldProjection.model_validate(json.loads(during.model_dump_json()))
    assert restored == during


def test_projection_world_block_never_carries_roles_or_twist_state() -> None:
    active = resolve_ruleset("uk_s4")
    state = _finale_state(4)
    state.secret_traitor_id = "p1"
    state.secret_traitor_active = True
    state.finale.status = FinaleStatus.ACTIVE
    state.finale.initial_roster_ids = ["p0", "p1", "p2", "p3"]
    projection = build_projection_from_state(
        state, "s", ruleset=active.world_projection_fields(), overlay=load_overlay(active)
    )
    world = json.dumps(projection.model_dump(mode="json")["world"]).lower()
    # Static room notes may mention "Faithful chairs"; no player-bound or role data.
    for marker in ('"role', "secret", '"p0"', '"p1"', "shortlist", "traitor_id", "recruit"):
        assert marker not in world, marker
    assert all(p.role_visible is None for p in projection.players if p.alive)
    # Without an overlay the projection is unchanged from P2a (world null).
    assert build_projection_from_state(state, "s").world is None


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_engine_snapshot_carries_the_season_world_block(ruleset_id, tmp_path) -> None:
    engine = GameEngineAsync(_config(ruleset_id))
    engine.event_bus = EventBus("snap", base_dir=tmp_path)
    engine.game_state.players = [Player(id="p0", name="P0", role=Role.FAITHFUL)]
    engine.event_bus.write_snapshot(engine._world_projection())
    data = json.loads((tmp_path / "snap" / "world_snapshot.json").read_text())
    overlay = load_overlay(resolve_ruleset(ruleset_id))
    assert data["world"]["ruleset_id"] == ruleset_id
    assert data["world"]["location_name"] == overlay["location"]["name"]
    assert [r["location_id"] for r in data["world"]["rooms"]] == [
        r["location_id"] for r in overlay["staging"]["rooms"]
    ]


# --- (3) season-appropriate casting ------------------------------------------


def test_casting_edition_must_match_the_ruleset() -> None:
    active = resolve_ruleset("uk_celebrity_s2")
    with pytest.raises(CastingError):
        validate_casting({"edition": "civilian", "origin_terms": ["UK"]}, active)
    with pytest.raises(CastingError):
        validate_casting({"edition": "celebrity", "origin_terms": ["UK"]}, active)


def test_casting_prefers_the_seasons_origins() -> None:
    irish = [_persona(f"ie{i}", location="Cork", archetype=f"a{i}") for i in range(6)]
    english = [_persona(f"uk{i}", location="London", archetype=f"b{i}") for i in range(6)]
    american = [_persona(f"us{i}", location="New York", archetype=f"c{i}") for i in range(6)]
    library = irish + english + american
    for rid, prefix in (("ie_s2", "ie"), ("uk_s3", "uk"), ("us_s5_new_blood", "us")):
        active = resolve_ruleset(rid)
        cast, report = select_cast(library, active, load_overlay(active), 5, rng=random.Random(7))
        assert len(cast) == 5 and all(p["name"].startswith(prefix) for p in cast), rid
        assert report.full_fit == 5 and report.shortfall == 0


def test_celebrity_edition_prefers_public_figures() -> None:
    celebs = [_persona(f"c{i}", occupation="comedian", archetype=f"a{i}") for i in range(4)]
    civilians = [_persona(f"n{i}", occupation="accountant", archetype=f"b{i}") for i in range(8)]
    active = resolve_ruleset("uk_celebrity_s2")
    cast, report = select_cast(civilians + celebs, active, load_overlay(active), 6, rng=random.Random(1))
    assert {p["name"] for p in cast} >= {c["name"] for c in celebs}
    assert report.full_fit == 4 and report.shortfall == 2
    assert persona_fit(celebs[0], load_overlay(active)["casting"]) == (True, True)


def test_casting_keeps_archetype_diversity_and_roster_size(caplog) -> None:
    for rid in SEASONS:
        active = resolve_ruleset(rid)
        size = active.mechanics["roster"]["size"]
        with caplog.at_level(logging.WARNING, logger="traitorsim.world.casting"):
            cast, report = select_cast(LIBRARY, active, load_overlay(active), size, rng=random.Random(3))
        assert len(cast) == size == report.roster_size
        assert len({id(p) for p in cast}) == size  # skeleton_ids repeat across batches
        counts = {}
        for p in cast:
            counts[p["archetype"]] = counts.get(p["archetype"], 0) + 1
        assert max(counts.values()) <= 2, rid
    # The shipped library is UK-heavy: the Irish cast is short and says so.
    assert any("ie_s2" in r.message and "season-fit" in r.message for r in caplog.records)


def test_casting_rejects_a_library_smaller_than_the_roster() -> None:
    active = resolve_ruleset("uk_s3")
    with pytest.raises(ValueError):
        select_cast(LIBRARY[:3], active, load_overlay(active), 22)


@pytest.mark.parametrize("ruleset_id", ["ie_s2", "uk_celebrity_s2"])
def test_engine_casts_from_the_season_overlay(ruleset_id, monkeypatch) -> None:
    seen = {}
    real = casting_mod.select_cast

    def spy(personas, active, overlay, count, **kwargs):
        seen.update(active=active.ruleset_id, overlay=overlay["ruleset_id"], count=count)
        return real(personas, active, overlay, count, **kwargs)

    monkeypatch.setattr(casting_mod, "select_cast", spy)
    engine = GameEngineAsync(_config(ruleset_id))
    engine._initialize_players()
    size = resolve_ruleset(ruleset_id).mechanics["roster"]["size"]
    assert seen == {"active": ruleset_id, "overlay": ruleset_id, "count": size}
    assert len(engine.game_state.players) == size
    assert all(p.backstory for p in engine.game_state.players)


# --- (4) non-fatal brand-leak validation ------------------------------------


def test_check_text_logs_and_never_raises(caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="traitorsim.world.brand_leaks"):
        finding = check_text("Meet me at Starbucks, I'll post it on Facebook.", "gm narration")
        assert check_text("Coffee from Cairngorm Coffee Roasters.", "gm narration") is None
        assert check_text(None, "x") is None
    assert finding.brands == ("facebook", "starbucks")
    assert any("brand-leak: gm narration" in r.message for r in caplog.records)


def test_persona_library_leaks_are_reported_not_fatal(caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="traitorsim.world.brand_leaks"):
        findings = check_personas(LIBRARY)
    # The shipped library has a handful of real-brand mentions; they are logged.
    assert findings and all(f.brands for f in findings)
    assert len([r for r in caplog.records if "brand-leak: persona" in r.message]) == len(findings)


def test_engine_init_logs_persona_brand_leaks_without_failing(monkeypatch) -> None:
    leaky = [
        _persona(f"x{i}", archetype=f"a{i}", backstory="Lives on WhatsApp." if i == 0 else "")
        for i in range(5)
    ]
    loader = SimpleNamespace(personas=leaky)
    monkeypatch.setattr(
        "src.traitorsim.persona.persona_loader.PersonaLoader", lambda *_a, **_k: loader
    )
    engine = GameEngineAsync(GameConfig(total_players=5, num_traitors=1, enable_event_log=False, voice_mode="disabled"))
    # setup_logger() reconfigures the root logger, so capture on the validator's own logger.
    records: list[logging.LogRecord] = []
    handler = logging.Handler(level=logging.WARNING)
    handler.emit = records.append  # type: ignore[method-assign]
    validator_log = logging.getLogger("traitorsim.world.brand_leaks")
    validator_log.addHandler(handler)
    try:
        engine._initialize_players()
    finally:
        validator_log.removeHandler(handler)
    assert len(engine.game_state.players) == 5
    assert any("persona x0" in r.getMessage() and "whatsapp" in r.getMessage() for r in records)


def test_gm_narration_brand_leak_is_logged_and_text_unchanged(monkeypatch, caplog) -> None:
    client = MagicMock()
    client.files.upload.return_value = SimpleNamespace(name="files/b", uri="https://example.invalid/b")
    client.interactions.create.return_value = SimpleNamespace(
        id="i1", output_text="The Faithfuls toasted with Starbucks coffee."
    )
    monkeypatch.setattr(gmi, "genai", SimpleNamespace(Client=MagicMock(return_value=client)))
    gm = gmi.GameMasterInteractions(GameState(), api_key="offline-test-key", world_bible_text="bible")
    import asyncio

    with caplog.at_level(logging.WARNING, logger="traitorsim.world.brand_leaks"):
        text = asyncio.run(gm._send_message_async("narrate"))
    assert text == "The Faithfuls toasted with Starbucks coffee."
    assert any("brand-leak: gm narration" in r.message for r in caplog.records)


def test_world_staging_projection_neutral_fallback() -> None:
    world = world_staging_projection({"ruleset_id": "fixture", "location": {"name": "the castle"}})
    assert world["fire"]["layout_id"] == "seated_fire_circle" and world["fire"]["stations"] is None
    assert [r["location_id"] for r in world["rooms"]] == list(STAGING_ROOM_IDS)

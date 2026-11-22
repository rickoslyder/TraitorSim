"""P1b: the engine runs the config-selected, frozen ruleset (default uk_s3)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.traitorsim.core import game_engine_async as engine_module
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix
from src.traitorsim.core.phase_graph import PhaseGraphError, initial_cursor
from src.traitorsim.core.rulesets import (
    ActiveRuleset,
    RulesetError,
    list_rulesets,
    load_ruleset,
    resolve_ruleset,
)
from src.traitorsim.events import EventBus
from src.traitorsim.events.schemas import WorldProjection

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "rulesets"


class QuietGM:
    async def announce_game_start_async(self, *args, **kwargs):
        return "start"


def _alt_config(**settings) -> GameConfig:
    return GameConfig.from_ruleset(
        "minimal_alt",
        ruleset_search_paths=[FIXTURES],
        enable_event_log=False,
        voice_mode="disabled",
        **settings,
    )


def _state(count: int, traitors: int = 1) -> GameState:
    state = GameState(day=1)
    state.players = [
        Player(
            id=f"p{i}",
            name=f"P{i}",
            role=Role.TRAITOR if i < traitors else Role.FAITHFUL,
            alive=True,
        )
        for i in range(count)
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    return state


# --- discovery --------------------------------------------------------------


def test_list_rulesets_reports_bundled_profiles_only_by_default() -> None:
    listed = list_rulesets()
    assert [entry["id"] for entry in listed] == [
        "ie_s2",
        "uk_celebrity_s2",
        "uk_s3",
        "uk_s4",
        "us_s5_new_blood",
    ]
    assert listed[2] == {
        "id": "uk_s3",
        "title": "The Traitors UK Series 3",
        "territory": "UK",
        "series": 3,
        "edition": "civilian",
        "fidelity": "approximate",
        "status": "runnable",
        "reasons": [],
    }
    # P4b: ie_s2 runs; P4c: uk_celebrity_s2 runs; P4d: uk_s4 runs (all
    # approximate). Only us_s5_new_blood stays refused.
    for entry in listed[:4]:
        assert entry["status"] == "runnable" and entry["reasons"] == []
        assert entry["fidelity"] == "approximate"
    entry = listed[4]
    assert entry["id"] == "us_s5_new_blood" and entry["status"] == "unrunnable"
    assert entry["reasons"] and all("unsupported value" in r for r in entry["reasons"])


def test_list_rulesets_includes_search_paths_and_skips_invalid(tmp_path: Path) -> None:
    alt = json.loads((FIXTURES / "minimal_alt.json").read_text(encoding="utf-8"))
    (tmp_path / "minimal_alt.json").write_text(json.dumps(alt), encoding="utf-8")
    bad = json.loads(json.dumps(alt))
    bad["identity"]["id"] = "broken_alt"
    bad["mechanics"]["dagger"] = {"enabled": True}
    (tmp_path / "broken_alt.json").write_text(json.dumps(bad), encoding="utf-8")
    (tmp_path / "not-an-id.json").write_text("{}", encoding="utf-8")
    malformed = json.loads(json.dumps(alt))
    malformed["identity"]["id"] = "malformed_alt"
    malformed["mechanics"]["finale"]["end_vote"] = "plurality"
    (tmp_path / "malformed_alt.json").write_text(json.dumps(malformed), encoding="utf-8")
    listed = {entry["id"]: entry for entry in list_rulesets(search_paths=[tmp_path])}
    assert sorted(listed) == [
        "broken_alt",
        "ie_s2",
        "minimal_alt",
        "uk_celebrity_s2",
        "uk_s3",
        "uk_s4",
        "us_s5_new_blood",
    ]
    # Well-formed but needs an unexecutable mechanic: listed, never runnable.
    assert listed["broken_alt"]["status"] == "unrunnable"
    assert listed["broken_alt"]["reasons"] == [
        "unsupported value True for mechanics.dagger.enabled: registered "
        "vocabulary that the engine cannot execute"
    ]
    with pytest.raises(RulesetError, match="unsupported value True"):
        resolve_ruleset("broken_alt", search_paths=[tmp_path])
    entry = {e["id"]: e for e in list_rulesets(search_paths=[FIXTURES])}["minimal_alt"]
    assert entry == {
        "id": "minimal_alt",
        "title": "Test-only minimal alternate profile",
        "territory": "IE",
        "series": 1,
        "edition": "civilian",
        "fidelity": "approximate",
        "status": "runnable",
        "reasons": [],
    }


# --- one resolved, frozen ruleset per game ----------------------------------


def test_default_engine_resolves_uk_s3_with_identical_engine_inputs() -> None:
    engine = GameEngineAsync(GameConfig(enable_event_log=False, voice_mode="disabled"))
    active = engine.ruleset
    assert isinstance(active, ActiveRuleset)
    assert active.ruleset_id == "uk_s3"
    v1 = load_ruleset("uk_s3")
    # Every value the engine used to read from load_ruleset("uk_s3") is unchanged.
    assert active.shield_max_holders == v1["shields"]["holders"]["maximum"] == 22
    assert active.seer_enabled is (v1["seer"]["enabled"] is True)
    for key in ("terminal_policy_pack_id", "minimum_roster", "target_roster"):
        assert active.finale_contract[key] == v1["finale"][key]
    assert (active.identity["id"], active.identity["version"]) == (
        v1["identity"]["id"],
        v1["identity"]["version"],
    )
    assert dict(active.cursor_identity) == {
        k: v
        for k, v in initial_cursor().to_dict().items()
        if k in {"ruleset_id", "ruleset_version", "graph_policy_id", "graph_policy_version"}
    }
    assert dict(active.projection_fields()) == {
        "ruleset_id": "uk_s3",
        "ruleset_title": "The Traitors UK Series 3",
        "ruleset_currency": "GBP",
        "ruleset_fidelity": "approximate",
    }


def test_active_ruleset_is_frozen() -> None:
    active = resolve_ruleset("minimal_alt", search_paths=[FIXTURES])
    with pytest.raises(TypeError):
        active.profile["mechanics"]["roster"]["size"] = 99
    with pytest.raises(AttributeError):
        active.profile = {}  # type: ignore[misc]


def test_engine_uses_selected_profile_mechanics() -> None:
    engine = GameEngineAsync(_alt_config(enable_seer=True))
    assert engine.ruleset.ruleset_id == "minimal_alt"
    assert engine.ruleset.currency == "EUR"
    assert engine.ruleset.shield_max_holders == 2
    # minimal_alt disables the Seer, so the director boundary refuses it even
    # with the config flag on; uk_s3 accepts the same request.
    with pytest.raises(ValueError, match="Seer is disabled"):
        engine.schedule_seer_directive(day=2)
    uk = GameEngineAsync(
        GameConfig.from_ruleset("uk_s3", enable_event_log=False, voice_mode="disabled")
    )
    assert uk.schedule_seer_directive(day=2).day == 2


def test_tie_draw_evidence_binds_the_selected_ruleset_identity() -> None:
    alt = GameEngineAsync(_alt_config())
    uk = GameEngineAsync(GameConfig(enable_event_log=False, voice_mode="disabled"))
    args = ({"p1": "p2", "p2": "p1"}, {"p3": "p1", "p4": "p2"}, ["p1", "p2"])
    assert alt._deterministic_tie_draw(*args)["digest"] != uk._deterministic_tie_draw(
        *args
    )["digest"]


@pytest.mark.asyncio
async def test_lifecycle_cursor_and_projection_use_selected_profile(tmp_path) -> None:
    config = _alt_config(max_days=3)
    config.enable_event_log = True
    bus = EventBus(session_id="alt_session", base_dir=tmp_path)
    engine = GameEngineAsync(config, event_bus=bus)
    engine.game_state = _state(10, traitors=2)
    engine.gm = QuietGM()  # type: ignore[assignment]
    engine._initialize_players = lambda: None  # type: ignore[method-assign]

    assert await engine.run_lifecycle_steps_async(max_steps=0) == "IN_PROGRESS"
    cursor = engine.game_state.phase_cursor
    assert cursor is not None
    assert (cursor["ruleset_id"], cursor["ruleset_version"]) == ("minimal_alt", "0.1.0")
    assert engine.game_state.export_phase_cursor() == cursor

    snapshot = json.loads(bus.snapshot_path.read_text(encoding="utf-8"))
    assert snapshot["schema_version"] == "v1"
    assert snapshot["ruleset_id"] == "minimal_alt"
    assert snapshot["ruleset_title"] == "Test-only minimal alternate profile"
    assert snapshot["ruleset_currency"] == "EUR"
    assert snapshot["ruleset_fidelity"] == "approximate"
    assert "fidelity" not in json.dumps(snapshot).replace("ruleset_fidelity", "")


@pytest.mark.asyncio
async def test_restore_rejects_cursor_bound_to_another_ruleset() -> None:
    engine = GameEngineAsync(_alt_config())
    engine.game_state = _state(10)
    engine.game_state.phase_cursor = initial_cursor().to_dict()  # uk_s3-bound
    with pytest.raises(PhaseGraphError, match="ruleset mismatch"):
        await engine.run_lifecycle_steps_async(max_steps=0)

    uk = GameEngineAsync(GameConfig(enable_event_log=False, voice_mode="disabled"))
    uk.game_state = _state(4)
    uk.game_state.phase_cursor = initial_cursor(
        ruleset_id="minimal_alt", ruleset_version="0.1.0"
    ).to_dict()
    with pytest.raises(PhaseGraphError, match="ruleset mismatch"):
        await uk.run_lifecycle_steps_async(max_steps=0)


# --- fail closed before any provider/agent initialization -------------------


def test_unsupported_primitive_rejected_before_provider_init(tmp_path, monkeypatch) -> None:
    alt = json.loads((FIXTURES / "minimal_alt.json").read_text(encoding="utf-8"))
    alt["identity"]["id"] = "bad_alt"
    alt["mechanics"]["finale"]["dilemma"] = "share_steal"
    (tmp_path / "bad_alt.json").write_text(json.dumps(alt), encoding="utf-8")

    def forbidden(*args, **kwargs):
        raise AssertionError("provider initialized before ruleset validation")

    monkeypatch.setattr(engine_module, "GameMasterInteractions", forbidden)
    monkeypatch.setattr(engine_module, "create_voice_emitter", forbidden)
    config = GameConfig(
        total_players=10,
        num_traitors=2,
        ruleset_id="bad_alt",
        ruleset_search_paths=(str(tmp_path),),
        enable_event_log=False,
    )
    with pytest.raises(RulesetError, match="unsupported value"):
        GameEngineAsync(config)
    with pytest.raises(RulesetError, match="(?i)unknown ruleset"):
        GameEngineAsync(GameConfig(ruleset_id="no_such_season", enable_event_log=False))


def test_engine_rejects_config_roster_that_contradicts_selected_profile() -> None:
    config = GameConfig(
        total_players=22,
        num_traitors=3,
        ruleset_id="minimal_alt",
        ruleset_search_paths=(str(FIXTURES),),
        enable_event_log=False,
        voice_mode="disabled",
    )
    with pytest.raises(RulesetError, match="does not match minimal_alt roster"):
        GameEngineAsync(config)


def test_fixture_search_path_cannot_shadow_default_engine_ruleset(tmp_path) -> None:
    alt = json.loads((FIXTURES / "minimal_alt.json").read_text(encoding="utf-8"))
    alt["identity"]["id"] = "uk_s3"
    (tmp_path / "uk_s3.json").write_text(json.dumps(alt), encoding="utf-8")
    engine = GameEngineAsync(
        GameConfig(
            ruleset_search_paths=(str(tmp_path),),
            enable_event_log=False,
            voice_mode="disabled",
        )
    )
    assert engine.ruleset.currency == "GBP"
    assert engine.ruleset.mechanics["roster"]["size"] == 22


# --- projection back-compat --------------------------------------------------


def test_world_projection_ruleset_fields_are_additive_and_optional() -> None:
    legacy = {
        "schema_version": "v1",
        "session_id": "s",
        "day": 1,
        "phase": "breakfast",
        "location_id": "breakfast_hall",
        "players": [],
        "prize_pot": 0.0,
        "alive_count": 0,
    }
    projection = WorldProjection.model_validate(legacy)
    dumped = projection.model_dump(mode="json")
    assert {k: dumped[k] for k in legacy} == legacy
    assert dumped["ruleset_id"] is None and dumped["ruleset_fidelity"] is None
    with pytest.raises(ValueError):
        WorldProjection.model_validate(dict(legacy, ruleset_fidelity="unknown"))

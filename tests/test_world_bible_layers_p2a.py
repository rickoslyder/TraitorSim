"""P2a: layered, season-aware World Bible and the role-safe player brief.

Layer (a) universal lore, (b) per-season overlay, (c) mechanics generated from
the active ruleset. The GM gets the composed host view; players get a brief
built only from public rules + lore + their own persona. Every test is
offline: the Gemini client is a mock and no provider is ever called.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.traitorsim.agents import game_master_interactions as gmi
from src.traitorsim.agents.concordia_player_backend import ConcordiaPlayerBackend
from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import Player
from src.traitorsim.core.ruleset_profiles import executed_parameters
from src.traitorsim.core.rulesets import list_rulesets, resolve_ruleset
from src.traitorsim.world import bible as bible_mod
from src.traitorsim.world.bible import (
    compose_gm_bible,
    compose_player_brief,
    load_overlay,
    player_brief_for,
)
from src.traitorsim.world.mechanics_prose import (
    HOST,
    PUBLIC,
    generate_mechanics_facts,
)
from tests.test_ie_s2_runnable_p4b import _engine, _night_one, _state
from tests.test_uk_s4_secret_traitor_p4d import REGULARS, SECRET, _uk4_engine
from tests.test_us_s5_accomplice_and_pardon_p4f import _nb_engine, _trial_night

ROOT = Path(__file__).resolve().parents[1]
SEASONS = ("uk_s3", "uk_s4", "uk_celebrity_s2", "ie_s2", "us_s5_new_blood")
# Words that only host-only mechanics use; none may reach a player.
HOST_ONLY_MARKERS = (
    "secret traitor",
    "shortlist",
    "accomplice",
    "pardon",
    "night-one recruit",
    "duel",
    "dagger-chest",
    "seer",
    "start as traitors",
    "reveal no role",
    "(host only)",
    "terminal policy",
    "executable parameters",
)


class FakeEntity:
    def __init__(self) -> None:
        self.observations: list[str] = []

    def observe(self, observation: str) -> None:
        self.observations.append(observation)


def _config(ruleset_id: str) -> GameConfig:
    if ruleset_id == "uk_s3":
        return GameConfig(enable_event_log=False, voice_mode="disabled")
    return GameConfig.from_ruleset(ruleset_id, enable_event_log=False, voice_mode="disabled")


def _sdk_prompt(engine, player_id: str) -> str:
    state = engine.game_state
    return PlayerAgentSDK(state.get_player(player_id), state, config=engine.config)._get_system_prompt()


def _concordia_brief(engine, player_id: str) -> str:
    entity = FakeEntity()
    state = engine.game_state
    ConcordiaPlayerBackend(
        player=state.get_player(player_id),
        game_state=state,
        config=engine.config,
        entity=entity,
    )
    assert len(entity.observations) == 1
    return entity.observations[0]


def _assert_no_host_markers(text: str) -> None:
    lowered = text.lower()
    for marker in HOST_ONLY_MARKERS:
        assert marker not in lowered, marker


def _ids_in(text: str, ids) -> set:
    return {pid for pid in ids if re.search(rf"\b{pid}\b", text, re.IGNORECASE)}


# --- layers: composition, generated mechanics, coverage ----------------------


def test_every_shipped_runnable_profile_has_an_overlay_and_full_templates() -> None:
    runnable = [e["id"] for e in list_rulesets() if e["status"] == "runnable"]
    assert sorted(runnable) == sorted(SEASONS)
    for ruleset_id in runnable:
        active = resolve_ruleset(ruleset_id)
        overlay = load_overlay(active)
        assert overlay["ruleset_id"] == ruleset_id and "fallback" not in overlay
        facts, untemplated = generate_mechanics_facts(active.mechanics)
        assert untemplated == [], (ruleset_id, untemplated)
        assert {f.path for f in facts} <= set(executed_parameters(active.mechanics))


def test_composed_gm_bible_differs_per_ruleset() -> None:
    texts = {rid: compose_gm_bible(resolve_ruleset(rid)).text for rid in SEASONS}
    assert len(set(texts.values())) == len(SEASONS)
    assert "Slane Castle" in texts["ie_s2"] and "Ardross Castle" not in texts["ie_s2"]
    assert "Siobhán McSweeney" in texts["ie_s2"]
    assert "Alan Cumming" in texts["us_s5_new_blood"]
    assert "chosen charities" in texts["uk_celebrity_s2"]
    assert "€50,000" in texts["ie_s2"] and "$250,000" in texts["us_s5_new_blood"]
    assert "Secret Traitor" in texts["uk_s4"] and "Secret Traitor" not in texts["uk_s3"]
    assert "Accomplice trial" in texts["us_s5_new_blood"]
    # Layer (a) is shared verbatim by every season.
    universal = (ROOT / "src/traitorsim/world/lore/universal.md").read_text(encoding="utf-8").strip()
    for text in texts.values():
        assert universal in text


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_mechanics_section_matches_the_profile(ruleset_id) -> None:
    active = resolve_ruleset(ruleset_id)
    text = compose_gm_bible(active).text
    mechanics = active.mechanics
    assert f"ruleset `{ruleset_id}` version {active.version}" in text
    # Every executed parameter appears with its exact profile value.
    params = text.split("### Executable parameters\n", 1)[1].split("\n\n", 1)[0]
    for path in executed_parameters(mechanics):
        section, name = path.split(".")
        value = mechanics[section][name]
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, (list, tuple)):
            rendered = "[" + ", ".join(str(v) for v in value) + "]"
        else:
            rendered = str(value)
        assert f"- `{path}`: {rendered}\n" in params + "\n", path
    facts, _ = generate_mechanics_facts(mechanics)
    for fact in facts:
        assert fact.text in text
    roster = mechanics["roster"]
    assert f"{roster['size']} contestants start the game." in text
    assert f"{roster['initial_traitors']} contestants start as Traitors" in text
    assert f"The finale at the fire starts with {mechanics['finale']['entry_count']} players." in text
    # No hand-written mechanics prose of another season leaks in.
    assert "`uk_s3` annex" not in text and "contract version 1.0.0" not in text


def test_uk_s3_bible_stays_semantically_equivalent_to_the_previous_one() -> None:
    text = compose_gm_bible(resolve_ruleset("uk_s3")).text
    # The checked-in reference copy is the generated uk_s3 bible.
    assert (ROOT / "WORLD_BIBLE.md").read_text(encoding="utf-8") == text
    # Every lore/flavour/archetype/persona/director section survives.
    for heading in (
        "The Castle Environment",
        "Atmospheric Elements",
        "Key Locations and Their Functions",
        "Core Archetypes",
        "Cultural Setting",
        "Historical Context",
        "In-Universe Brands and Products",
        "Game Show Lore",
        "Required Demographic Fields",
        "OCEAN Personality Traits",
        "Backstory Elements",
        "The Host/Director Role",
        "Twist Timing Guidelines",
        "Narrative Documentation",
    ):
        assert f"### {heading}" in text, heading
    for phrase in (
        "Ardross Castle",
        "River Alness",
        "Highland Spring Co.",
        "ScotNet",
        "The Aberdeen Blindside",
        "The Charismatic Leader",
        "Claudia Winkleman",
        "Traitors' Turret",
    ):
        assert phrase in text, phrase
    # The old uk_s3 annex claims, now generated from the profile.
    for claim in (
        "22 contestants start the game.",
        "3 contestants start as Traitors",
        "The fund is in GBP.",
        "The fund can reach at most £120,000.",
        "There is no Round Table on day one",
        "Each normal day runs: breakfast, mission, social time, Round Table, then the Traitors' night.",
        "A tied top vote goes to a revote on the tied players only, cast by everyone else.",
        "a recorded random draw among the tied players decides",
        "A Shield protects its holder from murder only, never from banishment.",
        "A standard recruitment night replaces that night's murder.",
        "Refusing an ultimatum means immediate murder.",
        "The Seer candidate is the biggest individual earner",
        "No murder follows the Seer reveal",
        "The finale at the fire starts with 4 players.",
        "The game ends automatically when 2 players remain.",
        "The game ends only if every finalist votes End.",
        "Players banished at the fire do not reveal their role.",
        "There is no Dagger this season.",
        "Traitors never win just by outnumbering the Faithfuls",
        "Missions are cooperative; Traitors have no secret objective to sabotage them.",
    ):
        assert claim in text, claim


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_engine_hands_the_gm_its_composed_season_bible(ruleset_id, monkeypatch) -> None:
    uploaded: list[str] = []

    def upload(*, file, config):
        uploaded.append(Path(file).read_text(encoding="utf-8"))
        return SimpleNamespace(name="files/bible", uri="https://example.invalid/bible")

    client = MagicMock()
    client.files.upload.side_effect = upload
    monkeypatch.setattr(gmi, "genai", SimpleNamespace(Client=MagicMock(return_value=client)))
    config = _config(ruleset_id)
    config.gemini_api_key = "offline-test-key"
    engine = GameEngineAsync(config)
    active = resolve_ruleset(ruleset_id)
    assert uploaded == [compose_gm_bible(active).text]
    instruction = engine.gm._get_system_instruction()
    assert load_overlay(active)["location"]["name"] in instruction
    client.interactions.create.assert_not_called()


def test_explicit_world_bible_path_still_overrides(tmp_path, monkeypatch) -> None:
    custom = tmp_path / "custom.md"
    custom.write_text("# custom bible\n", encoding="utf-8")
    seen = []
    client = MagicMock()
    client.files.upload.side_effect = lambda *, file, config: seen.append(Path(file).read_text()) or SimpleNamespace(name="x", uri="u")
    monkeypatch.setattr(gmi, "genai", SimpleNamespace(Client=MagicMock(return_value=client)))
    GameEngineAsync(GameConfig(enable_event_log=False, voice_mode="disabled", gemini_api_key="k", world_bible_path=str(custom)))
    assert seen == ["# custom bible\n"]


# --- the player brief: public rules + lore + own persona only ----------------


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_player_brief_has_public_rules_and_no_host_only_facts(ruleset_id) -> None:
    active = resolve_ruleset(ruleset_id)
    brief = compose_player_brief(active)
    facts, _ = generate_mechanics_facts(active.mechanics)
    for fact in facts:
        if fact.visibility == PUBLIC:
            assert fact.text in brief, fact.text
        else:
            assert fact.visibility == HOST
            assert fact.text not in brief, fact.text
    _assert_no_host_markers(brief)
    # Layer (a) production guidance (Director rules, archetype catalogue) is GM-only.
    assert "Director Agent" not in brief and "Core Archetypes" not in brief
    assert load_overlay(active)["show_title"] in brief


def test_player_brief_is_built_without_game_state_and_ignores_role() -> None:
    config = _config("uk_s4")
    player = Player(id="p01", name="Ada", role=Role.FAITHFUL, archetype_name="The Prodigy",
                    demographics={"age": 31, "location": "Leeds", "occupation": "Nurse"})
    faithful_view = player_brief_for(config, player)
    player.role = Role.TRAITOR
    player.was_recruited = True
    player.has_shield = True
    assert player_brief_for(config, player) == faithful_view
    assert "Ada" in faithful_view and "Leeds" in faithful_view and "The Prodigy" in faithful_view
    assert "traitor" not in faithful_view.split("## You", 1)[1].lower()
    _assert_no_host_markers(faithful_view)


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_both_backends_receive_the_season_brief(ruleset_id) -> None:
    engine = _engine(_state(count=8, traitors=2), ruleset_id=ruleset_id)
    overlay = load_overlay(resolve_ruleset(ruleset_id))
    for pid in ("p00", "p05"):
        prompt = _sdk_prompt(engine, pid)
        assert overlay["show_title"] in prompt and overlay["location"]["name"] in prompt
        assert bible_mod.player_world_brief_for_config(engine.config) in prompt
        brief = _concordia_brief(engine, pid)
        assert brief == player_brief_for(engine.config, engine.game_state.get_player(pid))
        _assert_no_host_markers(brief)
    if ruleset_id == "ie_s2":
        assert "Ardross" not in _sdk_prompt(engine, "p05")


# --- every existing concealment survives the brief ---------------------------


def test_uk_s4_active_secret_traitor_stays_hidden_in_player_prompts() -> None:
    engine = _uk4_engine(count=10)
    state = engine.game_state
    assert state.concealed_traitor_ids == [SECRET]
    for viewer in REGULARS + ["p05", "p09"]:  # regular Traitors and Faithfuls
        prompt = _sdk_prompt(engine, viewer)
        assert _ids_in(prompt, [SECRET]) == set(), viewer
        _assert_no_host_markers(prompt)
        brief = _concordia_brief(engine, viewer)
        assert _ids_in(brief, [SECRET]) == set(), viewer
        _assert_no_host_markers(brief)
    # She knows her teammates (existing private knowledge), but the brief adds
    # nothing about her twist.
    own = _sdk_prompt(engine, SECRET)
    assert _ids_in(own, REGULARS) == set(REGULARS)
    _assert_no_host_markers(own)


def test_ie_s2_unmet_night_one_recruit_learns_nobody_from_the_brief() -> None:
    engine = _engine(_state(count=8, traitors=3))
    state = engine.game_state
    recruit = state.get_player("p03")
    recruit.role = Role.TRAITOR
    recruit.was_recruited = True
    state.unmet_recruit_ids = ["p03"]
    prompt = _sdk_prompt(engine, "p03")
    assert _ids_in(prompt, ["p00", "p01", "p02"]) == set()
    assert "Living Traitor Teammates" not in prompt
    _assert_no_host_markers(prompt)
    brief = _concordia_brief(engine, "p03")
    assert _ids_in(brief, ["p00", "p01", "p02"]) == set()  # her own name is fine
    assert "traitor" not in brief.split("## You", 1)[1].lower()
    for faithful in ("p04", "p07"):
        assert _ids_in(_sdk_prompt(engine, faithful), ["p03"]) == set()
        _assert_no_host_markers(_concordia_brief(engine, faithful))


@pytest.mark.asyncio
async def test_ie_s2_real_night_one_keeps_briefs_identical() -> None:
    engine = _engine(_state(count=8, traitors=3), scripts={"p03": {"recruit": True}})
    before = {pid: _concordia_brief(engine, pid) for pid in ("p03", "p05")}
    await _night_one(engine)
    assert engine.game_state.get_player("p03").role is Role.TRAITOR
    assert {pid: _concordia_brief(engine, pid) for pid in ("p03", "p05")} == before


@pytest.mark.asyncio
async def test_us_s5_accomplice_status_and_pardon_offer_never_reach_players() -> None:
    engine = _nb_engine(
        day=3,
        scripts={"p00": {"murder": ["p04"]}, "p01": {"murder": ["p04"]}, "p03": {"recruit": True}},
    )
    state = engine.game_state
    await _trial_night(engine)
    assert state.get_player("p03").role is Role.TRAITOR and not state.get_player("p04").alive
    engine.grant_pardon(holder_id="p05", day=3)
    assert state.pardon_record is not None
    for viewer in ("p02", "p05", "p06"):  # Faithfuls, including the pardon holder
        prompt = _sdk_prompt(engine, viewer)
        assert _ids_in(prompt, ["p03"]) == set(), viewer
        _assert_no_host_markers(prompt)
        _assert_no_host_markers(_concordia_brief(engine, viewer))
    # The new Accomplice sees teammates via existing private knowledge only.
    own = _sdk_prompt(engine, "p03")
    _assert_no_host_markers(own)


def test_silenced_banishment_role_is_not_in_any_player_prompt() -> None:
    engine = _nb_engine(count=8, traitors=2, day=8)
    state = engine.game_state
    silenced = state.get_player("p01")  # a Traitor banished without a reveal
    silenced.alive = False
    state.banished_players.append("p01")
    assert "p01" not in state.publicly_revealed_role_ids
    for viewer in ("p02", "p05"):
        prompt = _sdk_prompt(engine, viewer)
        assert _ids_in(prompt, ["p01"]) == set()
        _assert_no_host_markers(prompt)
        brief = _concordia_brief(engine, viewer)
        assert _ids_in(brief, ["p01"]) == set()
    # The reveal stop point itself is host-only knowledge.
    stop = "The last banishment before the endgame and every banishment at the fire reveal no role."
    assert stop in compose_gm_bible(engine.ruleset).text
    assert stop not in _sdk_prompt(engine, "p02")

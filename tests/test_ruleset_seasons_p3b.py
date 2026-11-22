"""P3b season scenarios: ie_s2 and us_s5_new_blood shipped profiles.

Expected values come from traitorsim-research/season-rules-2026-11/
{ie-s02,us-s05-new-blood}.yaml. us_s5_new_blood needs mechanics the engine
cannot execute, so it must be refused at load with exact reasons and listed
as unrunnable, never silently dropped. P4b made ie_s2 runnable (approximate).
"""

from __future__ import annotations

import json
from importlib import resources

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.ruleset_primitives import unsupported_reasons
from src.traitorsim.core.ruleset_profiles import compute_fidelity
from src.traitorsim.core.rulesets import (
    RulesetError,
    UnrunnableRulesetError,
    list_rulesets,
    load_profile,
    load_ruleset,
    resolve_ruleset,
    validate_ruleset,
)

_SUFFIX = ": registered vocabulary that the engine cannot execute"

EXPECTED = {
    "ie_s2": {
        "identity": ("IE", 2, "civilian", "The Traitors Ireland Series 2"),
        "roster": (23, 3),
        "currency": "EUR",
        "ceiling": 50000,
        "reasons": [],
        "unsupported_gaps": set(),
        "omitted": {
            "dagger.source:traitors_gift",
            "prize.adjustments:shield_purchase",
            "murder.variants:death_row",
            "murder.mode:plain_sight",
            "murder.variants:blocked_by_mission",
            "twists.enabled:secret_relationship_mechanic",
        },
        "unknown_gaps": {
            "shield.failed_murder",
            "seer.enabled",
            "recruitment.standard_refusal",
            "banishment.role_reveal_stops_at",
            "finale.role_reveal",
            "finale.dilemma",
        },
    },
    "us_s5_new_blood": {
        "identity": ("US", 5, "civilian", "The Traitors: New Blood"),
        "roster": (22, 2),
        "currency": "USD",
        "ceiling": 250000,
        "reasons": [
            "unsupported value 'traitor_banish_bonus' for mechanics.prize.adjustments[0]" + _SUFFIX,
            "unsupported value 'accomplice_trial' for mechanics.recruitment.modes[2]" + _SUFFIX,
            "unsupported value 'last_banishment_before_endgame' for mechanics.banishment.role_reveal_stops_at"
            + _SUFFIX,
            "unsupported value 'pardon' for mechanics.banishment.override" + _SUFFIX,
        ],
        "unsupported_gaps": {
            "prize.adjustments",
            "recruitment.modes",
            "banishment.role_reveal_stops_at",
            "banishment.override",
        },
        "omitted": {
            "murder.variants:poisoned_apple",
            "murder.variants:poisoned_chalice",
            "murder.variants:death_parade",
            "finale.tie:fire_revote",
        },
        "unknown_gaps": {
            "dagger.enabled",
            "seer.enabled",
            "recruitment.modes",
            "recruitment.standard_refusal",
            "banishment.tie_second",
            "finale.dilemma",
        },
    },
}

SEASONS = sorted(EXPECTED)
REFUSED = [season for season in SEASONS if EXPECTED[season]["reasons"]]


def _raw(ruleset_id: str) -> dict:
    resource = resources.files("src.traitorsim.rulesets").joinpath(f"{ruleset_id}.json")
    return json.loads(resource.read_text(encoding="utf-8"))


@pytest.mark.parametrize("ruleset_id", REFUSED)
def test_season_is_refused_at_every_entry_point_with_exact_reasons(ruleset_id) -> None:
    reasons = EXPECTED[ruleset_id]["reasons"]
    with pytest.raises(UnrunnableRulesetError) as caught:
        validate_ruleset(_raw(ruleset_id))
    assert list(caught.value.reasons) == reasons
    for load in (load_ruleset, load_profile, resolve_ruleset, GameConfig.from_ruleset):
        with pytest.raises(UnrunnableRulesetError) as caught:
            load(ruleset_id)
        assert list(caught.value.reasons) == reasons


@pytest.mark.parametrize("ruleset_id", REFUSED)
def test_engine_refuses_season_before_any_provider(ruleset_id, monkeypatch) -> None:
    from src.traitorsim.core import game_engine_async as engine_module

    def forbidden(*args, **kwargs):
        raise AssertionError("provider initialized before ruleset validation")

    monkeypatch.setattr(engine_module, "GameMasterInteractions", forbidden)
    monkeypatch.setattr(engine_module, "create_voice_emitter", forbidden)
    size, traitors = EXPECTED[ruleset_id]["roster"]
    config = GameConfig(
        total_players=size,
        num_traitors=traitors,
        ruleset_id=ruleset_id,
        enable_event_log=False,
    )
    with pytest.raises(RulesetError, match="unsupported value"):
        GameEngineAsync(config)


@pytest.mark.parametrize("ruleset_id", REFUSED)
def test_season_is_listed_unrunnable_with_reasons(ruleset_id) -> None:
    listed = {entry["id"]: entry for entry in list_rulesets()}
    territory, series, edition, title = EXPECTED[ruleset_id]["identity"]
    assert listed[ruleset_id] == {
        "id": ruleset_id,
        "title": title,
        "territory": territory,
        "series": series,
        "edition": edition,
        "fidelity": "approximate",
        "status": "unrunnable",
        "reasons": EXPECTED[ruleset_id]["reasons"],
    }


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_roster_currency_and_ceiling_match_the_research_yaml(ruleset_id) -> None:
    expected = EXPECTED[ruleset_id]
    profile = _raw(ruleset_id)
    mechanics = profile["mechanics"]
    identity = profile["identity"]
    assert (identity["territory"], identity["series"], identity["edition"], identity["title"]) == expected["identity"]
    assert (mechanics["roster"]["size"], mechanics["roster"]["initial_traitors"]) == expected["roster"]
    assert mechanics["prize"]["currency"] == expected["currency"]
    assert mechanics["prize"]["ceiling"] == expected["ceiling"]
    # Franchise finale default; neither season uses share/steal.
    assert mechanics["finale"]["end_vote"] == "unanimous"
    assert mechanics["finale"]["terminal_at"] == 2
    assert mechanics["finale"]["prize_split"] == "traitors_split_equally_else_faithful_split_equally"
    assert mechanics["finale"]["dilemma"] == "none"
    # Undocumented powers stay off; the US S3 Seer and US S4 dagger are not imported.
    assert mechanics["seer"] == {"enabled": False}
    assert mechanics["dagger"] == {"enabled": False}


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_fidelity_label_and_gaps(ruleset_id) -> None:
    expected = EXPECTED[ruleset_id]
    fidelity = compute_fidelity(_raw(ruleset_id))
    assert fidelity["label"] == "approximate"
    by_reason: dict = {}
    for gap in fidelity["gaps"]:
        by_reason.setdefault(gap["reason"], set()).add(gap["parameter"])
    assert by_reason.get("unsupported by engine", set()) == expected["unsupported_gaps"]
    assert by_reason["season mechanic not modelled"] == expected["omitted"]
    # recruitment.modes is both unknown-sourced and unsupported; unsupported wins.
    assert expected["unknown_gaps"] - expected["unsupported_gaps"] <= by_reason["confidence unknown"]
    assert not expected["unsupported_gaps"] & set(fidelity["rules"])
    for param in expected["unknown_gaps"]:
        assert param not in fidelity["rules"]


def test_every_unsupported_value_is_registered_vocabulary() -> None:
    # Fail-closed reasons come from the registry, not from unknown values.
    assert unsupported_reasons("recruitment.modes", ["accomplice_trial"])
    assert unsupported_reasons("banishment.override", "pardon")
    assert unsupported_reasons("prize.adjustments", ["traitor_banish_bonus"])
    assert unsupported_reasons("banishment.role_reveal_stops_at", "last_banishment_before_endgame")
    # P4a: fire entry at 3 and 5 is executable now.
    assert unsupported_reasons("finale.entry_count", 3) == []
    assert unsupported_reasons("finale.entry_count", 5) == []
    # P4b: the two IE S2 mechanics are executable now.
    assert unsupported_reasons("recruitment.modes", ["early_recruit_chooses_murder"]) == []
    assert unsupported_reasons("banishment.tie_second", "dagger_chest") == []


def test_ie_s2_is_listed_runnable_and_loads_everywhere() -> None:
    listed = {entry["id"]: entry for entry in list_rulesets()}
    assert listed["ie_s2"] == {
        "id": "ie_s2",
        "title": "The Traitors Ireland Series 2",
        "territory": "IE",
        "series": 2,
        "edition": "civilian",
        "fidelity": "approximate",
        "status": "runnable",
        "reasons": [],
    }
    validate_ruleset(_raw("ie_s2"))
    for load in (load_ruleset, load_profile, resolve_ruleset):
        load("ie_s2")
    assert (GameConfig.from_ruleset("ie_s2").total_players, GameConfig.from_ruleset("ie_s2").num_traitors) == (23, 3)


def test_ie_s2_keeps_its_own_tie_rule_and_unknown_reveal_policy() -> None:
    fidelity = compute_fidelity(_raw("ie_s2"))
    mechanics = _raw("ie_s2")["mechanics"]
    # IE second tie is the dagger held by a non-tied player, not the UK draw.
    assert mechanics["banishment"]["tie_second"] == "dagger_chest"
    # Finale reveal policy is unknown: the UK S3+ silence is not imported as a rule.
    assert "banishment.role_reveal_stops_at" not in fidelity["rules"]
    assert "finale.role_reveal" not in fidelity["rules"]
    assert {"roster.size", "prize.ceiling", "finale.end_vote"} <= set(fidelity["rules"])


def test_us_s5_new_blood_second_tie_is_not_sourced_as_random() -> None:
    fidelity = compute_fidelity(_raw("us_s5_new_blood"))
    assert {"parameter": "banishment.tie_second", "reason": "confidence unknown"} in fidelity["gaps"]
    claims = [c for c in _raw("us_s5_new_blood")["provenance"] if c["claim"] == "banishment.tie_second"]
    assert [c["confidence"] for c in claims] == ["unknown"]

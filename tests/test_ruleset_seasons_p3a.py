"""P3a season scenarios: uk_s4 and uk_celebrity_s2 shipped profiles.

Expected values come from traitorsim-research/season-rules-2026-11/
{uk-s04,uk-celebrity-s02}.yaml and the broadcast-verified UK S4 E12 finale
check (evidence/traitorsim/uk-s04-finale/README.md). uk_s4 needs mechanics
the engine cannot execute, so it must be refused at load with exact reasons
and listed as unrunnable, never silently dropped. P4c made uk_celebrity_s2
runnable (approximate).
"""

from __future__ import annotations

import json
from importlib import resources

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.game_engine_async import GameEngineAsync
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
    "uk_s4": {
        "identity": ("UK", 4, "civilian", "The Traitors UK Series 4"),
        "roster": (22, 4),
        "currency": "GBP",
        "ceiling": 120000,
        "reasons": [],  # P4d: the Secret Traitor and shortlist murder run
        "unsupported_gaps": set(),
        "omitted": {
            "dagger.source:traitors_gift",
            "twists.enabled:questioning",
            "murder.variants:family_tree_cage",
            "murder.variants:blocked_by_mission",
            "twists.enabled:secret_relationship_mechanic",
        },
        "unknown_gaps": {"shield.failed_murder", "seer.enabled", "recruitment.enabled"},
    },
    "uk_celebrity_s2": {
        "identity": ("UK", 2, "celebrity", "The Celebrity Traitors UK Series 2"),
        "roster": (21, 2),
        "currency": "GBP",
        "ceiling": 100000,
        "reasons": [],  # P4c: the duel runs
        "unsupported_gaps": set(),
        "omitted": {
            "dagger.source:traitors_gift",
            "shield.source:traitors_gift",
            "shield.source:trustworthy_assigns_two",
            "shield.special:sacrifice_banks_money",
            "murder.mode:plain_sight",
            "murder.mode:face_to_face",
            "murder.variants:death_parade",
        },
        "unknown_gaps": {
            "shield.failed_murder",
            "seer.enabled",
            "banishment.role_reveal_stops_at",
            "finale.role_reveal",
            "finale.dilemma",
            "early_traitor_depletion.sole_traitor",
        },
    },
}

SEASONS = sorted(EXPECTED)
REFUSED = [season for season in SEASONS if EXPECTED[season]["reasons"]]


def _raw(ruleset_id: str) -> dict:
    resource = resources.files("src.traitorsim.rulesets").joinpath(f"{ruleset_id}.json")
    return json.loads(resource.read_text(encoding="utf-8"))


# P4c and P4d made both seasons runnable, so the refusal invariants of P3a
# now hold in their positive form: every load entry point accepts the season,
# the engine builds without refusing it, and it is listed runnable.
assert not REFUSED, "P3a seasons are all runnable; update EXPECTED if that changes"


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_season_loads_at_every_entry_point_with_no_reasons(ruleset_id) -> None:
    validate_ruleset(_raw(ruleset_id))
    for load in (load_ruleset, load_profile, resolve_ruleset):
        load(ruleset_id)
    config = GameConfig.from_ruleset(ruleset_id)
    assert (config.total_players, config.num_traitors) == EXPECTED[ruleset_id]["roster"]


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_engine_resolves_season_before_any_provider(ruleset_id, monkeypatch) -> None:
    from src.traitorsim.core import game_engine_async as engine_module

    order = []
    real_resolve = engine_module.resolve_ruleset

    def resolve(*args, **kwargs):
        order.append("ruleset")
        return real_resolve(*args, **kwargs)

    def provider(*args, **kwargs):
        order.append("provider")
        raise AssertionError("stop after the first provider")

    monkeypatch.setattr(engine_module, "resolve_ruleset", resolve)
    monkeypatch.setattr(engine_module, "create_voice_emitter", provider)
    monkeypatch.setattr(engine_module, "GameMasterInteractions", provider)
    size, traitors = EXPECTED[ruleset_id]["roster"]
    config = GameConfig(
        total_players=size,
        num_traitors=traitors,
        ruleset_id=ruleset_id,
        enable_event_log=False,
    )
    with pytest.raises(AssertionError, match="first provider"):
        GameEngineAsync(config)
    # The ruleset resolved (no RulesetError) before any provider was touched.
    assert order[:2] == ["ruleset", "provider"]


@pytest.mark.parametrize("ruleset_id", SEASONS)
def test_season_is_listed_runnable_with_no_reasons(ruleset_id) -> None:
    listed = {entry["id"]: entry for entry in list_rulesets()}
    territory, series, edition, title = EXPECTED[ruleset_id]["identity"]
    assert listed[ruleset_id] == {
        "id": ruleset_id,
        "title": title,
        "territory": territory,
        "series": series,
        "edition": edition,
        "fidelity": "approximate",
        "status": "runnable",
        "reasons": [],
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
    # Undocumented powers stay off; never copied from UK S3.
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
    assert expected["unknown_gaps"] <= by_reason["confidence unknown"]
    # An unexecutable value is never counted as a sourced rule.
    assert not expected["unsupported_gaps"] & set(fidelity["rules"])


def test_uk_s4_finale_rules_are_broadcast_verified() -> None:
    fidelity = compute_fidelity(_raw("uk_s4"))
    claims = {}
    for claim in _raw("uk_s4")["provenance"]:
        claims.setdefault(claim["claim"], []).append(claim)
    for param in (
        "finale.entry_count",
        "finale.mechanism",
        "finale.end_vote",
        "finale.continue_aggregation",
        "finale.terminal_at",
        "finale.role_reveal",
        "finale.prize_split",
        "finale.dilemma",
        "banishment.role_reveal_stops_at",
    ):
        broadcast = [
            c for c in claims[param]
            if c["confidence"] == "official" and "S4E12" in c.get("note", "")
        ]
        assert broadcast, param
        assert all("bbc.co.uk/iplayer" in c["source_url"] for c in broadcast)
        assert param in fidelity["rules"]
    # The S3 pack is only the project's approximation of the S4 fire.
    assert {"parameter": "finale.terminal_policy_pack", "reason": "confidence inferred"} in fidelity["gaps"]


def test_uk_celebrity_s2_unknowns_never_become_rules() -> None:
    fidelity = compute_fidelity(_raw("uk_celebrity_s2"))
    for param in ("finale.role_reveal", "banishment.role_reveal_stops_at", "recruitment.standard_refusal"):
        assert param not in fidelity["rules"]
    # Charity cap and cast size are BBC Media Centre official.
    assert {"roster.size", "prize.ceiling", "prize.currency"} <= set(fidelity["rules"])

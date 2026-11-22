"""Schema-v2 season profiles: primitive registry, provenance, fidelity, selection."""

from __future__ import annotations

import copy
import json
from importlib import resources
from pathlib import Path

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.ruleset_primitives import (
    PRIMITIVES,
    EnumParam,
    REQUIRED_PRIMITIVES,
    registry_markdown_table,
)
from src.traitorsim.core.rulesets import (
    RulesetError,
    load_profile,
    load_ruleset,
    ruleset_fidelity,
    to_profile,
    validate_ruleset,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "rulesets"
REPO_ROOT = Path(__file__).resolve().parents[1]


def _alt() -> dict:
    return json.loads((FIXTURES / "minimal_alt.json").read_text(encoding="utf-8"))


def _uk_v1() -> dict:
    resource = resources.files("src.traitorsim.rulesets").joinpath("uk_s3.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def _set(data: dict, path: tuple, value) -> dict:
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return data


# --- fixture selection ------------------------------------------------------


def test_fixture_is_test_only_and_not_shipped() -> None:
    shipped = resources.files("src.traitorsim.rulesets")
    assert not shipped.joinpath("minimal_alt.json").is_file()
    with pytest.raises(RulesetError, match="(?i)unknown ruleset"):
        load_ruleset("minimal_alt")


def test_fixture_loads_through_load_ruleset_with_search_path() -> None:
    contract = load_ruleset("minimal_alt", search_paths=[FIXTURES])
    assert contract["schema_version"] == 2
    assert contract["identity"]["id"] == "minimal_alt"
    assert contract["mechanics"]["roster"]["size"] == 10
    assert contract["mechanics"]["prize"]["currency"] == "EUR"
    with pytest.raises(TypeError):
        contract["mechanics"]["roster"]["size"] = 11


def test_fixture_is_selected_via_config_and_engine_uses_its_roster() -> None:
    config = GameConfig.from_ruleset(
        "minimal_alt",
        ruleset_search_paths=[FIXTURES],
        enable_event_log=False,
        voice_mode="disabled",
    )
    assert config.ruleset_id == "minimal_alt"
    assert (config.total_players, config.num_traitors) == (10, 2)
    engine = GameEngineAsync(config)
    assert engine.config.ruleset_id == "minimal_alt"
    assert engine.config.total_players == 10
    with pytest.raises(RulesetError, match="players"):
        GameConfig.from_ruleset("minimal_alt", ruleset_search_paths=[FIXTURES], total_players=22)


def test_uk_s3_remains_the_default() -> None:
    from src.traitorsim import __main__ as cli

    config = cli.build_config(cli.parse_args([]), environ={})
    assert config.ruleset_id == "uk_s3"
    assert (config.total_players, config.num_traitors) == (22, 3)
    # Bundled ids always win over search paths: a fixture dir cannot shadow uk_s3.
    assert load_ruleset("uk_s3", search_paths=[FIXTURES])["schema_version"] == 1


def test_file_identity_must_match_requested_id(tmp_path: Path) -> None:
    (tmp_path / "other_id.json").write_text(json.dumps(_alt()), encoding="utf-8")
    with pytest.raises(RulesetError, match="declares identity"):
        load_ruleset("other_id", search_paths=[tmp_path])


@pytest.mark.parametrize("bad_id", ["../uk_s3", "UK_S3", "", 3, "a/b"])
def test_ruleset_ids_are_path_safe(bad_id) -> None:
    with pytest.raises(RulesetError, match="(?i)unknown ruleset"):
        load_ruleset(bad_id, search_paths=[FIXTURES])


# --- fail-closed primitive registry ----------------------------------------


@pytest.mark.parametrize(
    "path, value, match",
    [
        (("mechanics", "finale", "dilemma"), "share_steal", "unsupported value"),
        (("mechanics", "finale", "dilemma"), "verraad_trouw", "unsupported value"),
        (("mechanics", "dagger", "enabled"), True, "unsupported value"),
        (("mechanics", "shield", "protects"), "murder_and_next_banishment", "unsupported value"),
        (("mechanics", "banishment", "tie_second"), "revote_tied_immune", "unsupported value"),
        (("mechanics", "banishment", "role_reveal_stops_at"), "never", "unsupported value"),
        (("mechanics", "recruitment", "modes"), ["blackmail"], "unsupported value"),
        (("mechanics", "murder", "variants"), ["death_match"], "unsupported value"),
        (("mechanics", "finale", "entry_count"), "3_or_4", "unsupported value"),
        (("mechanics", "early_traitor_depletion", "majority_autowin"), True, "unsupported value"),
        (("mechanics", "finale", "terminal_policy_pack"), "au_s2_three_player_dilemma", "unsupported value"),
        (("mechanics", "finale", "end_vote"), "plurality", "unknown value"),
        (("mechanics", "prize", "currency"), "BTC", "unknown value"),
        (("mechanics", "finale", "role_reveal"), 0, "unknown value"),
        (("mechanics", "roster", "size"), 2, "outside"),
        (("mechanics", "roster", "initial_traitors"), 10, "Faithful"),
        (("mechanics", "shield", "max_holders"), 11, "max_holders"),
        (("mechanics", "prize", "minimum"), 60000, "minimum"),
        (("identity", "edition"), "junior", "edition"),
        (("identity", "version"), "1", "semver"),
        (("schema_version",), 3, "schema_version"),
    ],
)
def test_unsupported_or_unknown_values_are_rejected_at_load(
    tmp_path: Path, path, value, match
) -> None:
    corrupted = _set(_alt(), path, value)
    with pytest.raises(RulesetError, match=match):
        validate_ruleset(corrupted)
    (tmp_path / "minimal_alt.json").write_text(json.dumps(corrupted), encoding="utf-8")
    with pytest.raises(RulesetError):
        load_ruleset("minimal_alt", search_paths=[tmp_path])
    with pytest.raises(RulesetError):
        GameConfig.from_ruleset("minimal_alt", ruleset_search_paths=[tmp_path])


def test_unregistered_primitives_and_parameters_are_rejected() -> None:
    extra_primitive = _alt()
    extra_primitive["mechanics"]["secret_traitor"] = {"cloak": "red"}
    with pytest.raises(RulesetError, match="unregistered primitives"):
        validate_ruleset(extra_primitive)
    extra_param = _set(_alt(), ("mechanics", "shield", "colour"), "gold")
    with pytest.raises(RulesetError, match="unregistered parameters"):
        validate_ruleset(extra_param)
    missing = _alt()
    del missing["mechanics"]["finale"]
    with pytest.raises(RulesetError, match="missing primitives"):
        validate_ruleset(missing)
    disabled_with_params = _set(_alt(), ("mechanics", "seer", "uses"), 1)
    with pytest.raises(RulesetError, match="disabled seer"):
        validate_ruleset(disabled_with_params)


def test_registry_never_marks_a_value_both_ways_and_covers_required_primitives() -> None:
    for name in (
        "roster", "prize", "shield", "dagger", "seer", "recruitment", "murder",
        "banishment", "early_traitor_depletion", "finale",
    ):
        assert name in REQUIRED_PRIMITIVES
    for primitive in PRIMITIVES.values():
        for param in primitive.params.values():
            element = getattr(param, "element", param)
            if isinstance(element, EnumParam):
                for value in element.supported:
                    assert not element.is_unsupported(value)
    table = registry_markdown_table()
    assert "`finale.dilemma` | none | share_steal, verraad_trouw |" in table


def test_registry_table_in_docs_matches_code() -> None:
    doc = (REPO_ROOT / "docs" / "rulesets.md").read_text(encoding="utf-8")
    assert registry_markdown_table() in doc


# --- provenance + fidelity --------------------------------------------------


def test_provenance_claims_are_validated() -> None:
    for claim, match in (
        ({"claim": "roster.size", "source_url": "nope", "confidence": "official"}, "source_url"),
        ({"claim": "roster.size", "source_url": "https://x.example", "confidence": "high"}, "confidence"),
        ({"claim": "roster.colour", "source_url": "https://x.example", "confidence": "press"}, "unregistered"),
        (
            {"claim": "roster.size", "value": 12, "source_url": "https://x.example", "confidence": "press"},
            "contradicts",
        ),
    ):
        profile = _alt()
        profile["provenance"].append(claim)
        with pytest.raises(RulesetError, match=match):
            validate_ruleset(profile)
    empty = _alt()
    empty["provenance"] = []
    with pytest.raises(RulesetError, match="provenance"):
        validate_ruleset(empty)


def _fully_sourced(confidence: str) -> dict:
    profile = _alt()
    profile["provenance"] = [
        {"claim": f"{name}.{param}", "source_url": "https://x.example/s", "confidence": confidence}
        for name, section in profile["mechanics"].items()
        for param in section
    ]
    return profile


def test_fidelity_is_faithful_only_when_every_executed_parameter_is_sourced() -> None:
    assert ruleset_fidelity(_fully_sourced("press"))["label"] == "faithful"
    assert ruleset_fidelity(_fully_sourced("official"))["gaps"] == ()

    fan = _fully_sourced("fan-wiki")
    result = ruleset_fidelity(fan)
    assert result["label"] == "approximate"
    assert all(gap["reason"] == "fan-wiki not accepted" for gap in result["gaps"])
    fan["fidelity_policy"]["accept_fan_wiki"] = True
    assert ruleset_fidelity(fan)["label"] == "faithful"

    for weak in ("inferred", "unknown"):
        result = ruleset_fidelity(_fully_sourced(weak))
        assert result["label"] == "approximate"
        assert result["rules"] == ()

    partial = _fully_sourced("official")
    partial["provenance"].pop()
    result = ruleset_fidelity(partial)
    assert result["label"] == "approximate"
    assert result["gaps"][0]["reason"] == "unsourced"


def test_unknown_claim_never_counts_even_beside_a_weak_claim() -> None:
    profile = _fully_sourced("official")
    profile["provenance"] = [c for c in profile["provenance"] if c["claim"] != "roster.size"]
    profile["provenance"].append(
        {"claim": "roster.size", "source_url": "https://x.example/u", "confidence": "unknown"}
    )
    result = ruleset_fidelity(profile)
    assert "roster.size" not in result["rules"]
    assert {"parameter": "roster.size", "reason": "confidence unknown"} in [dict(g) for g in result["gaps"]]


def test_omitted_season_mechanics_make_a_profile_approximate() -> None:
    profile = _fully_sourced("official")
    profile["omitted"] = [
        {"mechanic": "murder.variants:death_match", "source_url": "https://x.example", "confidence": "fan-wiki"}
    ]
    assert ruleset_fidelity(profile)["label"] == "approximate"


def test_fixture_and_uk_s3_report_honest_fidelity() -> None:
    alt = load_profile("minimal_alt", search_paths=[FIXTURES])
    assert alt["fidelity"]["label"] == "approximate"
    uk = load_profile("uk_s3")
    assert uk["identity"]["edition"] == "civilian"
    assert uk["fidelity"]["label"] == "approximate"
    gap_params = {gap["parameter"] for gap in uk["fidelity"]["gaps"]}
    # BBC does not say what a shield hit does in the UK; never a rule.
    assert "shield.failed_murder" in gap_params
    assert "murder.variants:death_match" in gap_params
    assert "finale.prize_split" in uk["fidelity"]["rules"]
    assert "prize.ceiling" in uk["fidelity"]["rules"]


# --- uk_s3 back-compat + profile-level assertions ---------------------------


def test_uk_s3_v1_adapts_to_a_valid_v2_profile() -> None:
    profile = to_profile(load_ruleset("uk_s3"))
    validate_ruleset(profile)
    mechanics = profile["mechanics"]
    assert (mechanics["roster"]["size"], mechanics["roster"]["initial_traitors"]) == (22, 3)
    assert mechanics["prize"]["currency"] == "GBP"
    assert mechanics["prize"]["ceiling"] == 120000
    assert mechanics["finale"]["terminal_policy_pack"] == "uk_s3_vote_or_end"
    assert mechanics["finale"]["prize_split"] == "traitors_split_equally_else_faithful_split_equally"


@pytest.mark.parametrize(
    "path, value, match",
    [
        (("mechanics", "roster", "size"), 20, "uk_s3 roster"),
        (("mechanics", "roster", "initial_traitors"), 4, "uk_s3 roster"),
        (("mechanics", "prize", "currency"), "EUR", "GBP"),
        (("mechanics", "prize", "ceiling"), 100000, "uk_s3 prize"),
        (("identity", "edition"), "celebrity", "uk_s3 identity"),
    ],
)
def test_uk_s3_invariants_are_profile_level_assertions(path, value, match) -> None:
    profile = _set(to_profile(load_ruleset("uk_s3")), path, value)
    profile["mechanics"]["shield"]["max_holders"] = 20
    with pytest.raises(RulesetError, match=match):
        validate_ruleset(profile)
    # The same values are legal for a different profile id (uk_s3 citations,
    # which would now contradict the edited value, are dropped).
    other = copy.deepcopy(profile)
    other["identity"]["id"] = "not_uk_s3"
    other["provenance"] = [
        {key: item for key, item in claim.items() if key != "value"}
        for claim in other["provenance"]
    ]
    validate_ruleset(other)


@pytest.mark.parametrize(
    "path, value, match",
    [
        (("roster", "initial_traitors"), 4, "uk_s3 roster"),
        (("prize", "currency"), "EUR", "GBP"),
        (("prize", "ceiling"), 100000, "uk_s3 prize"),
    ],
)
def test_v1_uk_s3_invariants_still_enforced_via_profile(path, value, match) -> None:
    with pytest.raises(RulesetError, match=match):
        validate_ruleset(_set(_uk_v1(), path, value))

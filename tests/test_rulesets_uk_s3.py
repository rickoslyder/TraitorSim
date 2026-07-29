"""Golden contract tests for the frozen UK Series 3 mechanics ruleset."""

import copy
import json
from importlib import resources
from pathlib import Path
import os
import subprocess
import sys

import pytest

from src.traitorsim.core.rulesets import RulesetError, load_ruleset

REPO_ROOT = Path(__file__).resolve().parents[1]


def _raw_contract() -> dict:
    resource = resources.files("src.traitorsim.rulesets").joinpath("uk_s3.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def test_uk_s3_contract_is_packaged_as_json_resource() -> None:
    resource = resources.files("src.traitorsim.rulesets").joinpath("uk_s3.json")
    assert resource.is_file()
    assert resource.read_text(encoding="utf-8").lstrip().startswith("{")


def test_setuptools_includes_ruleset_json_in_installed_package() -> None:
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.setuptools.package-data]" in pyproject
    assert '"traitorsim.rulesets" = ["*.json"]' in pyproject


def test_loader_uses_installed_package_resource_namespace(tmp_path: Path) -> None:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(REPO_ROOT / "src")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from traitorsim.core.rulesets import load_ruleset; "
                "print(load_ruleset('uk_s3')['identity']['id'])"
            ),
        ],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "uk_s3"


def test_loaded_contract_is_deeply_immutable_and_loads_are_isolated() -> None:
    first = load_ruleset("uk_s3")
    with pytest.raises(TypeError):
        first["prize"]["ceiling"] = 1
    with pytest.raises(TypeError):
        first["normal_cycle"]["phases"][0] = "turret"

    second = load_ruleset("uk_s3")
    assert second is not first
    assert second["prize"]["ceiling"] == 120000
    assert second["normal_cycle"]["phases"][0] == "breakfast"


def test_loader_resolves_only_the_frozen_ruleset_identity() -> None:
    from src.traitorsim.core.rulesets import RulesetError, load_ruleset

    contract = load_ruleset("uk_s3")
    assert contract["schema_version"] == 1
    assert contract["identity"] == {
        "id": "uk_s3",
        "version": "1.0.0",
        "territory": "UK",
        "series": 3,
    }

    try:
        load_ruleset("uk")
    except RulesetError as error:
        assert "unknown ruleset" in str(error).lower()
    else:
        raise AssertionError("ambiguous ruleset IDs must be rejected")


def test_roster_prize_opening_and_normal_cycle_are_season_specific() -> None:
    contract = load_ruleset("uk_s3")

    assert contract["roster"] == {
        "active_contestants": 22,
        "initial_traitors": 3,
        "initial_traitors_scope": "this_season_only",
        "opening_train_twist": "separately_modelled_before_active_roster",
    }
    assert contract["prize"] == {
        "currency": "GBP",
        "minimum": 0,
        "ceiling": 120000,
    }
    assert contract["opening"]["day_1_round_table"] is False
    assert contract["opening"]["sequence"] == (
        "opening_train_twist",
        "host_role_selection",
        "opening_mission",
        "turret",
    )
    assert contract["opening"]["first_turret_murder_before_normal_breakfast"] is True
    assert contract["normal_cycle"]["phases"] == (
        "breakfast",
        "mission",
        "public_social_deliberation",
        "round_table",
        "turret",
    )
    assert contract["normal_cycle"]["twist_overrides_must_be_explicit"] is True
    assert contract["normal_cycle"]["twist_overrides"] == (
        "opening",
        "recruitment_night",
        "seer_final_transition",
        "finale",
    )
    graph = contract["phase_graph"]
    assert graph["policy_id"] == "uk_s3_lifecycle"
    assert graph["policy_version"] == "1.0.0"
    assert graph["pre_cursor_resolved"] == (
        "opening_train_twist",
        "host_role_selection",
    )
    assert graph["opening_executable"] == (
        "DAY_START",
        "OPENING_MISSION",
        "TURRET",
    )
    assert graph["normal_executable"] == (
        "DAY_START",
        "BREAKFAST",
        "MISSION",
        "PUBLIC_SOCIAL_DELIBERATION",
        "ROUND_TABLE",
        "TURRET",
    )


def test_round_table_ballots_reveals_ties_and_role_reveals_are_explicit() -> None:
    round_table = load_ruleset("uk_s3")["round_table"]

    assert round_table["deliberation"] == "public"
    assert round_table["ordinary_ballot"] == "private_written"
    assert round_table["reveal"] == {
        "visibility": "public",
        "order": "sequential",
        "explanation_required": True,
    }
    assert round_table["tie"]["runoff_targets"] == "highest_tied_contestants_only"
    assert round_table["tie"]["runoff_voters"] == "alive_non_tied_contestants"
    assert round_table["tie"]["second_deadlock"] == "random_among_still_tied"
    assert round_table["tie"]["confidence"] == "medium"
    assert round_table["tie"]["provenance"] == "secondary_uk_format_record"
    assert round_table["tie"]["not_universal"] is True
    assert round_table["ordinary_banishment_role_reveal"] is True
    assert round_table["final_stage_banishment_role_reveal"] is False


def test_shields_and_collaborative_murder_have_bounded_lifecycles() -> None:
    contract = load_ruleset("uk_s3")
    shields = contract["shields"]
    murder = contract["murder"]

    assert shields["holders"]["minimum"] == 0
    assert shields["holders"]["maximum"] == 22
    assert shields["protection"] == ("murder",)
    assert shields["protects_from_banishment"] is False
    assert shields["visibility"] == "per_grant"
    assert shields["allowed_grant_visibility"] == ("public", "private")
    assert shields["expiry"] == "after_designated_murder_cycle"
    assert murder["decision"] == "collaborative_traitor_team"
    assert murder["traitors_know_teammates"] is True
    assert murder["eligible_targets"] == "alive_faithful_only"
    assert murder["shield_resolution_required"] is True


def test_recruitment_has_director_triggered_standard_and_ultimatum_outcomes() -> None:
    recruitment = load_ruleset("uk_s3")["recruitment"]

    assert recruitment["director_triggered"] is True
    assert recruitment["automatic_after_traitor_banishment"] is False
    assert recruitment["eligible_target"] == "alive_faithful"
    assert recruitment["standard"] == {
        "offer": "seduction",
        "accept": "becomes_traitor",
        "decline": "remains_faithful",
        "ordinary_murder_replaced": True,
        "accept_night_resolution": "no_ordinary_murder",
        "decline_night_resolution": "no_ordinary_murder",
        "decline_confidence": "medium",
    }
    assert recruitment["sole_traitor_ultimatum"] == {
        "offer": "join_or_die",
        "accept": "becomes_traitor",
        "decline": "recruitment_target_murdered_immediately",
        "ordinary_murder_replaced": True,
        "accept_night_resolution": "traitor_pair_may_murder_one_other_alive_faithful",
        "decline_night_resolution": "no_additional_murder",
    }
    assert recruitment["role_transition_timing"] == "on_acceptance"
    assert recruitment["team_knowledge_refresh"] == "immediate"


def test_uk_s3_seer_vests_conditionally_and_ends_ordinary_murder() -> None:
    seer = load_ruleset("uk_s3")["seer"]

    assert seer["enabled"] is True
    assert seer["candidate"] == "relevant_mission_highest_individual_earner"
    assert seer["vesting_condition"] == "candidate_survives_relevant_banishment"
    assert seer["uses"] == 1
    assert seer["reveal"] == "one_target_true_role_privately_to_seer"
    assert seer["target_must_answer_truthfully"] is True
    assert seer["public_account_may_be_false"] is True
    assert seer["ordinary_murder_after_reveal"] is False
    assert seer["transition"] == "no_murder_final_sequence"


def test_missions_do_not_assign_traitors_a_sabotage_objective() -> None:
    missions = load_ruleset("uk_s3")["missions"]
    assert missions["shared_prize_building"] is True
    assert missions["role_conditioned_sabotage"] is False
    assert missions["poor_performance_can_be_personal"] is True


def test_finale_has_both_valid_end_conditions_and_automatic_minimum_termination() -> (
    None
):
    contract = load_ruleset("uk_s3")
    winner = contract["winner"]
    finale = contract["finale"]

    assert winner["determined_only_after"] == "valid_end_condition"
    assert finale["valid_end_conditions"] == (
        "unanimous_end",
        "minimum_roster_reached",
    )
    assert finale["minimum_roster_termination"] == "automatic"
    assert finale["end_vote_available_above_minimum"] is True
    assert finale["winner_before_valid_end"] is None
    assert winner["arithmetic_parity"] == "not_terminal"


def test_finale_is_the_only_winner_resolution_and_has_no_murder_or_reveals() -> None:
    contract = load_ruleset("uk_s3")
    winner = contract["winner"]
    finale = contract["finale"]

    assert winner["arithmetic_parity"] == "not_terminal"
    assert winner["timeout"] == "unresolved_not_inferred"
    assert winner["determined_only_after"] == "valid_end_condition"
    assert winner["after_valid_end"] == {
        "any_traitor_remains": "traitors_win_prize",
        "no_traitor_remains": "surviving_faithful_share_prize",
    }
    assert finale["entry"] == "after_final_round_table_at_target_roster"
    assert finale["target_roster"] == 4
    assert finale["minimum_roster"] == 2
    assert finale["valid_end_conditions"] == (
        "unanimous_end",
        "minimum_roster_reached",
    )
    assert finale["minimum_roster_termination"] == "automatic"
    assert finale["end_vote_available_above_minimum"] is True
    assert finale["decision_options"] == ("end", "banish")
    assert finale["end_requires"] == "unanimous_end"
    assert finale["banish_vote"] == "private_ballot_then_public_sequential_reveal"
    assert finale["loop"] == "repeat_end_or_banish_after_each_banishment_above_minimum"
    assert finale["murder_allowed"] is False
    assert finale["banishment_role_reveal"] is False
    assert finale["winner_before_valid_end"] is None
    assert finale["terminal_policy_pack_id"] == "uk_s3_vote_or_end"


def test_knowledge_views_are_distinct_and_dagger_is_version_gated() -> None:
    contract = load_ruleset("uk_s3")
    knowledge = contract["knowledge_views"]
    dagger = contract["capabilities"]["dagger"]

    assert tuple(knowledge) == (
        "public",
        "contestant",
        "traitor_team",
        "host",
        "audience",
    )
    assert knowledge["public"]["living_roles"] == "hidden"
    assert knowledge["contestant"]["own_role"] == "known"
    assert (
        knowledge["contestant"]["other_roles"]
        == "revealed_events_and_private_powers_only"
    )
    assert knowledge["traitor_team"]["living_teammates"] == "known"
    assert knowledge["host"]["ground_truth"] == "complete"
    assert knowledge["audience"]["ground_truth"] == "complete_broadcast_view"
    assert dagger["enabled"] is False
    assert dagger["uk_s3_status"] == "absent"
    assert dagger["legitimate_elsewhere"] is True
    assert dagger["documented_example"] == "us_s4"
    assert dagger["not_fabricated"] is True


def test_contract_records_source_hierarchy_urls_and_unresolved_claims() -> None:
    provenance = load_ruleset("uk_s3")["provenance"]

    assert provenance["hierarchy"] == (
        "official_broadcaster",
        "episode_level_secondary",
        "project_intent",
    )
    source_urls = {source["url"] for source in provenance["sources"]}
    assert (
        "https://www.bbc.co.uk/programmes/articles/2xRtJpWRbKcwPdXs7bZnxxH/the-traitors-how-the-show-works"
        in source_urls
    )
    assert (
        "https://www.bbc.co.uk/mediacentre/mediapacks/the-traitors-series-3-claudia-winkleman"
        in source_urls
    )
    assert "https://www.bbc.com/news/articles/c8xqgr44nd7o" in source_urls
    assert "https://www.peacocktv.com/blog/how-the-traitors-finale-works" in source_urls
    assert (
        "https://www.peacocktv.com/blog/dagger-twist-on-the-traitors-explained"
        in source_urls
    )
    assert (
        "https://en.wikipedia.org/wiki/The_Traitors_(British_TV_series)" in source_urls
    )
    assert provenance["unresolved"] == (
        "No public UK S3 production rulebook establishes every tie-voter edge case.",
        "Standard recruitment decline causing no murder is not stated verbatim by the BBC.",
        "Late-game murder stopping is represented only where the UK S3 Seer sequence establishes it.",
    )


def test_validator_accepts_the_real_resource_and_rejects_malformed_schema() -> None:
    from src.traitorsim.core.rulesets import validate_ruleset

    validate_ruleset(_raw_contract())
    for malformed in ([], {}, {"schema_version": 1}):
        with pytest.raises(RulesetError):
            validate_ruleset(malformed)


def test_validator_rejects_identity_phase_numeric_and_shield_corruptions() -> None:
    from src.traitorsim.core.rulesets import validate_ruleset

    corruptions = (
        (("identity", "id"), "uk"),
        (("identity", "version"), "2.0.0"),
        (("normal_cycle", "phases"), ["breakfast", "turret"]),
        (
            ("normal_cycle", "phases"),
            ["breakfast", "mission", "social", "round_table", "turret"],
        ),
        (("phase_graph", "policy_id"), "other_lifecycle"),
        (("phase_graph", "opening_executable"), ["DAY_START", "BREAKFAST", "TURRET"]),
        (("roster", "active_contestants"), -1),
        (("roster", "initial_traitors"), -1),
        (("prize", "minimum"), -1),
        (("prize", "ceiling"), -1),
        (("shields", "holders", "minimum"), -1),
        (("shields", "holders", "maximum"), 23),
        (("shields", "holders", "maximum"), -1),
    )
    for path, bad_value in corruptions:
        corrupted = copy.deepcopy(_raw_contract())
        target = corrupted
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = bad_value
        with pytest.raises(RulesetError, match=".+"):
            validate_ruleset(corrupted)


def test_validator_rejects_forbidden_winner_dagger_and_finale_policies() -> None:
    from src.traitorsim.core.rulesets import validate_ruleset

    corruptions = (
        (("winner", "arithmetic_parity"), "traitor_win"),
        (("winner", "timeout"), "surviving_traitor_wins"),
        (("winner", "determined_only_after"), "valid_unanimous_end"),
        (("capabilities", "dagger", "enabled"), True),
        (("finale", "murder_allowed"), True),
        (("finale", "banishment_role_reveal"), True),
        (("finale", "winner_before_valid_end"), "traitor"),
        (("finale", "end_requires"), "majority_end"),
        (("finale", "minimum_roster"), 5),
        (("finale", "valid_end_conditions"), ["unanimous_end"]),
        (("finale", "minimum_roster_termination"), "requires_vote"),
        (("finale", "end_vote_available_above_minimum"), False),
        (("finale", "terminal_policy_pack_id"), "us_s2_vote_or_end"),
        (("finale", "terminal_policy_pack_id"), "not_a_pack"),
        (("finale", "terminal_policy_pack_id"), ""),
        (("round_table", "final_stage_banishment_role_reveal"), True),
        (("seer", "ordinary_murder_after_reveal"), True),
    )
    for path, bad_value in corruptions:
        corrupted = copy.deepcopy(_raw_contract())
        target = corrupted
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = bad_value
        with pytest.raises(RulesetError, match=".+"):
            validate_ruleset(corrupted)

    missing_minimum_termination = copy.deepcopy(_raw_contract())
    del missing_minimum_termination["finale"]["minimum_roster_termination"]
    with pytest.raises(RulesetError, match="minimum roster must terminate"):
        validate_ruleset(missing_minimum_termination)

    missing_terminal_policy = copy.deepcopy(_raw_contract())
    del missing_terminal_policy["finale"]["terminal_policy_pack_id"]
    with pytest.raises(RulesetError, match="terminal policy"):
        validate_ruleset(missing_terminal_policy)


def test_validator_rejects_cross_field_contract_drift() -> None:
    from src.traitorsim.core.rulesets import validate_ruleset

    corruptions = (
        (("normal_cycle", "twist_overrides"), ["opening"]),
        (("round_table", "tie", "provenance"), "official_bbc_rulebook"),
        (("recruitment", "standard", "accept"), "remains_faithful"),
        (
            ("recruitment", "sole_traitor_ultimatum", "accept_night_resolution"),
            "no_ordinary_murder",
        ),
        (("seer", "reveal"), "public_role_reveal"),
        (("winner", "after_valid_end", "any_traitor_remains"), "faithful_win"),
        (("finale", "entry"), "arithmetic_parity"),
        (("finale", "loop"), "single_vote"),
        (("finale", "banish_vote"), "public_show_of_hands"),
        (("knowledge_views", "public", "living_roles"), "visible"),
        (("capabilities", "dagger", "legitimate_elsewhere"), False),
    )
    for path, bad_value in corruptions:
        corrupted = copy.deepcopy(_raw_contract())
        target = corrupted
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = bad_value
        with pytest.raises(RulesetError, match=".+"):
            validate_ruleset(corrupted)

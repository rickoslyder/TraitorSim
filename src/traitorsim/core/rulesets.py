"""Small standard-library loader and validator for bundled mechanics contracts.

Two on-disk formats are accepted:

* schema v1: the legacy, frozen ``uk_s3`` contract. It is validated by the
  v1 checks below, then adapted to a schema-v2 profile and re-validated by the
  generic primitive registry plus the ``uk_s3`` profile-level assertions.
* schema v2: a season profile composed of registered mechanic primitives
  (see ``ruleset_primitives`` and ``ruleset_profiles``).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Optional, Sequence

from .phase_graph import (
    UK_S3_GRAPH_POLICY_ID,
    UK_S3_GRAPH_POLICY_VERSION,
    PhaseGraphError,
    validate_phase_graph_policy,
)
from .ruleset_primitives import ROSTER_ENTRY_REVEAL_STOPS
from .ruleset_profiles import (
    ProfileError,
    UnrunnableProfileError,
    adapt_uk_s3_v1,
    compute_fidelity,
    validate_profile,
)
from .terminal_policies import (
    LayoutId,
    RoleRevealMode,
    TerminalFamily,
    TerminalPolicyError,
    TerminalTieKind,
    get_admitted_terminal_policy_pack,
)

Ruleset = Mapping[str, Any]

_UK_S3_TERMINAL_POLICY_PACK_ID = "uk_s3_vote_or_end"

_EXPECTED_IDENTITY = {
    "id": "uk_s3",
    "version": "1.0.0",
    "territory": "UK",
    "series": 3,
}
_EXPECTED_PHASES = (
    "breakfast",
    "mission",
    "public_social_deliberation",
    "round_table",
    "turret",
)
_REQUIRED_SECTIONS = (
    "identity",
    "roster",
    "prize",
    "opening",
    "normal_cycle",
    "phase_graph",
    "round_table",
    "shields",
    "murder",
    "recruitment",
    "seer",
    "missions",
    "winner",
    "finale",
    "knowledge_views",
    "capabilities",
    "provenance",
)


class RulesetError(ValueError):
    """Raised when a ruleset cannot be resolved or is invalid."""


class UnrunnableRulesetError(RulesetError):
    """A well-formed ruleset that needs mechanics the engine cannot execute.

    ``reasons`` holds every ``unsupported value ...`` message.
    """

    def __init__(self, message: str, reasons: Sequence[str]) -> None:
        super().__init__(message)
        self.reasons = tuple(reasons)


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _section(contract: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = contract.get(name)
    if not isinstance(value, Mapping):
        raise RulesetError(f"Malformed schema: {name!r} must be an object")
    return value


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RulesetError(message)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _integer(value: Any, name: str) -> int:
    if not _is_int(value):
        raise RulesetError(f"{name} must be an integer")
    return value


def _number(value: Any, name: str) -> int | float:
    if not _is_number(value):
        raise RulesetError(f"{name} must be numeric")
    return value


def _validate_uk_s3_terminal_policy_pack_id(pack_id: object) -> None:
    """Fail closed unless the finale selects the admitted UK S3 terminal pack."""
    if not isinstance(pack_id, str) or not pack_id:
        raise RulesetError(
            "finale terminal policy pack id must be a non-empty string"
        )
    if pack_id != _UK_S3_TERMINAL_POLICY_PACK_ID:
        raise RulesetError(
            "uk_s3 finale terminal policy pack must be "
            f"{_UK_S3_TERMINAL_POLICY_PACK_ID!r}"
        )
    try:
        pack = get_admitted_terminal_policy_pack(pack_id)
    except TerminalPolicyError as error:
        raise RulesetError(f"unknown or unvalidated terminal policy pack: {pack_id!r}") from error
    pack.validate()
    family = pack.family
    if (
        family.family is not TerminalFamily.VOTE_OR_END
        or family.territory != "UK"
        or family.series != 3
        or family.validated is not True
    ):
        raise RulesetError(
            "uk_s3 terminal policy pack must be the validated UK S3 vote-or-end family"
        )
    if pack.role_reveal.mode is not RoleRevealMode.NONE:
        raise RulesetError(
            "uk_s3 terminal policy pack must use terminal role reveal mode none"
        )
    if pack.layout.layout_id is not LayoutId.SEATED_FIRE_CIRCLE:
        raise RulesetError(
            "uk_s3 terminal policy pack must use seated_fire_circle layout"
        )
    if pack.tie is None or pack.tie.kind is not (
        TerminalTieKind.UK_TIED_TARGET_RUNOFF_THEN_DETERMINISTIC_DRAW
    ):
        raise RulesetError(
            "uk_s3 terminal policy pack must use UK runoff-then-deterministic-draw ties"
        )
    if pack.tie.allow_random_loss is not False:
        raise RulesetError("uk_s3 terminal policy pack cannot allow random loss")


def validate_ruleset(contract: object) -> None:
    """Validate a v1 (legacy uk_s3) contract or a schema-v2 season profile.

    Fails closed on any primitive value the engine cannot execute.
    """
    if not isinstance(contract, Mapping):
        raise RulesetError("Malformed schema: ruleset root must be an object")
    version = contract.get("schema_version")
    if type(version) is int and version == 2:
        try:
            validate_profile(contract)
        except UnrunnableProfileError as error:
            raise UnrunnableRulesetError(str(error), error.reasons) from error
        except ProfileError as error:
            raise RulesetError(str(error)) from error
        return
    _validate_v1_contract(contract)
    try:
        validate_profile(adapt_uk_s3_v1(contract))
    except ProfileError as error:
        raise RulesetError(str(error)) from error


def _validate_v1_contract(contract: Mapping[str, Any]) -> None:
    """Validate the frozen v1 ``uk_s3`` schema and its cross-field invariants."""
    if (
        type(contract.get("schema_version")) is not int
        or contract["schema_version"] != 1
    ):
        raise RulesetError("Malformed schema: schema_version must be integer 1 or 2")
    for name in _REQUIRED_SECTIONS:
        _section(contract, name)

    identity = _section(contract, "identity")
    _require(dict(identity) == _EXPECTED_IDENTITY, "Wrong ruleset identity or version")

    roster = _section(contract, "roster")
    active = _integer(roster.get("active_contestants"), "active contestant count")
    traitors = _integer(roster.get("initial_traitors"), "initial Traitor count")
    _require(active > 0, "active contestant count must be positive")
    _require(
        0 < traitors <= active,
        "initial Traitor count must be positive and fit the roster",
    )
    _require(
        roster.get("initial_traitors_scope") == "this_season_only",
        "initial Traitor count must remain season-scoped",
    )
    _require(
        roster.get("opening_train_twist") == "separately_modelled_before_active_roster",
        "opening train twist must be separately modelled",
    )

    prize = _section(contract, "prize")
    minimum = _number(prize.get("minimum"), "prize minimum")
    ceiling = _number(prize.get("ceiling"), "prize ceiling")
    _require(
        isinstance(prize.get("currency"), str) and bool(prize.get("currency")),
        "prize currency must be a non-empty string",
    )
    _require(minimum >= 0, "prize minimum cannot be negative")
    _require(ceiling >= 0, "prize ceiling cannot be negative")
    _require(minimum <= ceiling, "prize bounds are inconsistent")

    opening = _section(contract, "opening")
    _require(
        opening.get("day_1_round_table") is False, "uk_s3 has no Day-1 Round Table"
    )
    _require(
        tuple(opening.get("sequence", ()))
        == ("opening_train_twist", "host_role_selection", "opening_mission", "turret"),
        "invalid opening phase names or order",
    )
    _require(
        opening.get("first_turret_murder_before_normal_breakfast") is True,
        "first Turret murder must precede normal breakfast",
    )

    normal_cycle = _section(contract, "normal_cycle")
    phases = normal_cycle.get("phases")
    if not isinstance(phases, Sequence) or isinstance(phases, (str, bytes)):
        raise RulesetError("normal phases must be an array")
    _require(tuple(phases) == _EXPECTED_PHASES, "invalid normal phase names or order")
    _require(
        normal_cycle.get("twist_overrides_must_be_explicit") is True,
        "twist overrides must be explicit",
    )
    _require(
        tuple(normal_cycle.get("twist_overrides", ()))
        == ("opening", "recruitment_night", "seer_final_transition", "finale"),
        "invalid explicit twist overrides",
    )

    try:
        validate_phase_graph_policy(contract.get("phase_graph"))
    except PhaseGraphError as error:
        raise RulesetError(str(error)) from error

    round_table = _section(contract, "round_table")
    reveal = _section(round_table, "reveal")
    tie = _section(round_table, "tie")
    _require(
        round_table.get("deliberation") == "public",
        "Round Table must deliberate publicly",
    )
    _require(
        round_table.get("ordinary_ballot") == "private_written",
        "ordinary ballots must be private",
    )
    _require(
        reveal.get("visibility") == "public"
        and reveal.get("order") == "sequential"
        and reveal.get("explanation_required") is True,
        "ordinary vote reveal settings are inconsistent",
    )
    _require(
        tie.get("runoff_targets") == "highest_tied_contestants_only"
        and tie.get("runoff_voters") == "alive_non_tied_contestants"
        and tie.get("second_deadlock") == "random_among_still_tied"
        and tie.get("confidence") == "medium"
        and tie.get("provenance") == "secondary_uk_format_record"
        and tie.get("not_universal") is True,
        "uk_s3 tie policy or confidence is invalid",
    )
    _require(
        round_table.get("ordinary_banishment_role_reveal") is True,
        "ordinary banishments must reveal role",
    )
    _require(
        round_table.get("final_stage_banishment_role_reveal") is False,
        "UK S3 final-stage banishments cannot reveal role",
    )

    shields = _section(contract, "shields")
    holders = _section(shields, "holders")
    shield_min = _integer(holders.get("minimum"), "Shield holder minimum")
    shield_max = _integer(holders.get("maximum"), "Shield holder maximum")
    _require(
        0 <= shield_min <= shield_max <= active,
        "impossible Shield holder cardinality",
    )
    _require(shield_min == 0, "Shield cardinality must permit zero holders")
    _require(
        tuple(shields.get("protection", ())) == ("murder",), "Shield is murder-only"
    )
    _require(
        shields.get("protects_from_banishment") is False,
        "Shield cannot block banishment",
    )
    _require(
        shields.get("visibility") == "per_grant"
        and set(shields.get("allowed_grant_visibility", ())) == {"public", "private"},
        "Shield visibility must be recorded per grant",
    )
    _require(
        shields.get("expiry") == "after_designated_murder_cycle",
        "Shield expiry must name its designated murder cycle",
    )

    murder = _section(contract, "murder")
    _require(
        murder.get("decision") == "collaborative_traitor_team"
        and murder.get("traitors_know_teammates") is True
        and murder.get("eligible_targets") == "alive_faithful_only"
        and murder.get("shield_resolution_required") is True,
        "murder collaboration, knowledge, target, or protection policy is invalid",
    )

    recruitment = _section(contract, "recruitment")
    standard = _section(recruitment, "standard")
    ultimatum = _section(recruitment, "sole_traitor_ultimatum")
    _require(
        recruitment.get("director_triggered") is True
        and recruitment.get("automatic_after_traitor_banishment") is False,
        "recruitment must be director-triggered rather than automatic",
    )
    _require(
        recruitment.get("eligible_target") == "alive_faithful"
        and recruitment.get("role_transition_timing") == "on_acceptance"
        and recruitment.get("team_knowledge_refresh") == "immediate"
        and standard.get("offer") == "seduction"
        and standard.get("accept") == "becomes_traitor"
        and standard.get("decline") == "remains_faithful"
        and standard.get("decline_confidence") == "medium"
        and standard.get("ordinary_murder_replaced") is True
        and standard.get("accept_night_resolution") == "no_ordinary_murder"
        and standard.get("decline_night_resolution") == "no_ordinary_murder",
        "standard recruitment night replacement is inconsistent",
    )
    _require(
        ultimatum.get("offer") == "join_or_die"
        and ultimatum.get("accept") == "becomes_traitor"
        and ultimatum.get("ordinary_murder_replaced") is True
        and ultimatum.get("decline") == "recruitment_target_murdered_immediately"
        and ultimatum.get("accept_night_resolution")
        == "traitor_pair_may_murder_one_other_alive_faithful"
        and ultimatum.get("decline_night_resolution") == "no_additional_murder",
        "sole-Traitor ultimatum resolution is inconsistent",
    )

    seer = _section(contract, "seer")
    _require(
        seer.get("enabled") is True
        and seer.get("candidate") == "relevant_mission_highest_individual_earner"
        and seer.get("vesting_condition") == "candidate_survives_relevant_banishment"
        and seer.get("uses") == 1
        and seer.get("reveal") == "one_target_true_role_privately_to_seer"
        and seer.get("target_must_answer_truthfully") is True
        and seer.get("public_account_may_be_false") is True
        and seer.get("ordinary_murder_after_reveal") is False
        and seer.get("transition") == "no_murder_final_sequence",
        "UK S3 Seer vesting, use, or murder transition is inconsistent",
    )

    missions = _section(contract, "missions")
    _require(
        missions.get("shared_prize_building") is True
        and missions.get("role_conditioned_sabotage") is False,
        "role-conditioned mission sabotage is not canonical uk_s3 behavior",
    )

    winner = _section(contract, "winner")
    _require(
        winner.get("arithmetic_parity") == "not_terminal",
        "parity cannot determine a winner",
    )
    _require(
        winner.get("timeout") == "unresolved_not_inferred",
        "timeout cannot infer a winner",
    )
    _require(
        winner.get("determined_only_after") == "valid_end_condition",
        "winner must be determined only after a valid end",
    )
    after_valid_end = _section(winner, "after_valid_end")
    _require(
        after_valid_end.get("any_traitor_remains") == "traitors_win_prize"
        and after_valid_end.get("no_traitor_remains")
        == "surviving_faithful_share_prize",
        "post-End winner policy is inconsistent",
    )

    finale = _section(contract, "finale")
    target_roster = _integer(finale.get("target_roster"), "finale target roster")
    minimum_roster = _integer(finale.get("minimum_roster"), "finale minimum roster")
    _require(
        2 <= minimum_roster <= target_roster <= active,
        "finale roster bounds are inconsistent",
    )
    _require(target_roster == 4 and minimum_roster == 2, "uk_s3 finale roster is fixed")
    _require(
        tuple(finale.get("valid_end_conditions", ()))
        == ("unanimous_end", "minimum_roster_reached"),
        "finale must end by unanimous End or reaching the minimum roster",
    )
    _require(
        finale.get("minimum_roster_termination") == "automatic",
        "reaching the minimum roster must terminate the finale automatically",
    )
    _require(
        finale.get("end_vote_available_above_minimum") is True,
        "the End vote must be available above the minimum roster",
    )
    _require(
        finale.get("entry") == "after_final_round_table_at_target_roster",
        "finale entry is inconsistent",
    )
    _require(
        finale.get("end_requires") == "unanimous_end", "finale End must be unanimous"
    )
    _require(
        tuple(finale.get("decision_options", ())) == ("end", "banish"),
        "invalid finale decisions",
    )
    _require(
        finale.get("banish_vote") == "private_ballot_then_public_sequential_reveal"
        and finale.get("loop")
        == "repeat_end_or_banish_after_each_banishment_above_minimum",
        "finale Banish loop is inconsistent",
    )
    _require(finale.get("murder_allowed") is False, "murder is forbidden in the finale")
    _require(
        finale.get("banishment_role_reveal") is False, "finale role reveal is forbidden"
    )
    _require(
        finale.get("winner_before_valid_end") is None,
        "winner cannot exist before valid End",
    )
    _validate_uk_s3_terminal_policy_pack_id(finale.get("terminal_policy_pack_id"))

    knowledge = _section(contract, "knowledge_views")
    _require(
        set(knowledge) == {"public", "contestant", "traitor_team", "host", "audience"},
        "knowledge views must be separate and complete",
    )
    public = _section(knowledge, "public")
    contestant = _section(knowledge, "contestant")
    traitor_team = _section(knowledge, "traitor_team")
    host = _section(knowledge, "host")
    audience = _section(knowledge, "audience")
    _require(
        public.get("living_roles") == "hidden"
        and contestant.get("own_role") == "known"
        and contestant.get("other_roles") == "revealed_events_and_private_powers_only"
        and traitor_team.get("living_teammates") == "known"
        and host.get("ground_truth") == "complete"
        and audience.get("ground_truth") == "complete_broadcast_view",
        "knowledge-view boundaries are inconsistent",
    )

    capabilities = _section(contract, "capabilities")
    dagger = _section(capabilities, "dagger")
    _require(dagger.get("enabled") is False, "Dagger cannot be enabled in uk_s3")
    _require(
        dagger.get("uk_s3_status") == "absent"
        and dagger.get("legitimate_elsewhere") is True
        and dagger.get("documented_example") == "us_s4"
        and dagger.get("not_fabricated") is True,
        "Dagger version provenance must be preserved",
    )

    provenance = _section(contract, "provenance")
    _require(
        bool(provenance.get("sources")), "ruleset source provenance cannot be empty"
    )
    _require(
        bool(provenance.get("unresolved")),
        "unresolved public mechanics must be explicit",
    )


_RULESET_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


def _read_ruleset_json(
    ruleset_id: object, search_paths: Sequence[str | Path] = ()
) -> dict:
    data = _read_unvalidated_json(ruleset_id, search_paths)
    validate_ruleset(data)
    return data


def _read_unvalidated_json(
    ruleset_id: object, search_paths: Sequence[str | Path] = ()
) -> dict:
    """Read one ruleset file and check its declared id; no rule validation."""
    if not isinstance(ruleset_id, str) or not _RULESET_ID_RE.match(ruleset_id):
        raise RulesetError(f"Unknown ruleset: {ruleset_id!r}")
    package_root = (__package__ or "traitorsim.core").rsplit(".", 1)[0]
    candidates: list = [
        resources.files(f"{package_root}.rulesets").joinpath(f"{ruleset_id}.json")
    ]
    candidates.extend(Path(path) / f"{ruleset_id}.json" for path in search_paths)
    for resource in candidates:
        if not resource.is_file():
            continue
        try:
            data = json.loads(resource.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RulesetError(f"Unable to read {ruleset_id} ruleset") from error
        if not isinstance(data, dict):
            raise RulesetError("Malformed schema: ruleset root must be an object")
        declared = (data.get("identity") or {}).get("id")
        if declared != ruleset_id:
            raise RulesetError(
                f"ruleset file {ruleset_id!r} declares identity {declared!r}"
            )
        return data
    raise RulesetError(f"Unknown ruleset: {ruleset_id!r}")


def load_ruleset(
    ruleset_id: str, *, search_paths: Sequence[str | Path] = ()
) -> Ruleset:
    """Load, validate, and return a fresh deeply immutable ruleset.

    Bundled package rulesets resolve first; ``search_paths`` (e.g. test fixture
    directories) are consulted only for ids not shipped in the package. The
    returned object keeps its on-disk shape (v1 for ``uk_s3``).
    """
    return _freeze(_read_ruleset_json(ruleset_id, search_paths))


def to_profile(contract: Mapping[str, Any]) -> dict:
    """Return the schema-v2 profile view of a validated v1 or v2 contract."""
    data = _thaw(contract)
    if data.get("schema_version") == 2:
        return data
    return adapt_uk_s3_v1(data)


def load_profile(
    ruleset_id: str, *, search_paths: Sequence[str | Path] = ()
) -> Ruleset:
    """Load a ruleset as a frozen schema-v2 profile with its computed fidelity."""
    profile = to_profile(_read_ruleset_json(ruleset_id, search_paths))
    profile["fidelity"] = compute_fidelity(profile)
    return _freeze(profile)


def ruleset_fidelity(contract: Mapping[str, Any]) -> Mapping[str, Any]:
    """Computed fidelity label (``faithful``/``approximate``) plus gaps."""
    return _freeze(compute_fidelity(to_profile(contract)))


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(item) for item in value]
    return value


DEFAULT_RULESET_ID = "uk_s3"

# Phase-graph policies the engine can execute, keyed by policy id -> version.
_GRAPH_POLICY_VERSIONS = {UK_S3_GRAPH_POLICY_ID: UK_S3_GRAPH_POLICY_VERSION}


@dataclass(frozen=True)
class ActiveRuleset:
    """One resolved, validated, deeply immutable ruleset for a single game.

    ``contract`` keeps the on-disk shape (v1 for ``uk_s3``); ``profile`` is the
    schema-v2 view (with computed ``fidelity``) that the engine reads mechanic
    parameters from. Both are frozen mappings.
    """

    contract: Ruleset
    profile: Ruleset

    @property
    def identity(self) -> Mapping[str, Any]:
        return self.profile["identity"]

    @property
    def ruleset_id(self) -> str:
        return self.identity["id"]

    @property
    def version(self) -> str:
        return self.identity["version"]

    @property
    def title(self) -> str:
        return self.identity["title"]

    @property
    def mechanics(self) -> Mapping[str, Any]:
        return self.profile["mechanics"]

    @property
    def currency(self) -> str:
        return self.mechanics["prize"]["currency"]

    @property
    def fidelity(self) -> Mapping[str, Any]:
        return self.profile["fidelity"]

    @property
    def fidelity_label(self) -> str:
        return self.fidelity["label"]

    @property
    def shield_max_holders(self) -> int:
        return self.mechanics["shield"]["max_holders"]

    @property
    def shield_enabled(self) -> bool:
        """``shield.enabled``: missions may grant Shields only when True."""
        return self.mechanics["shield"]["enabled"] is True

    def recruitment_mode_enabled(self, mode: object) -> bool:
        """Whether a director recruitment mode is listed in ``recruitment.modes``.

        ``standard`` maps to the profile vocabulary ``standard_offer``; every
        other ``RecruitmentMode`` value is its own vocabulary name.
        """
        recruitment = self.mechanics["recruitment"]
        if recruitment["enabled"] is not True:
            return False
        value = getattr(mode, "value", mode)
        name = "standard_offer" if value == "standard" else value
        return name in recruitment["modes"]

    @property
    def director_recruitment_policy_applies(self) -> bool:
        """Whether the engine's inferred director recruitment policy may run.

        True for an enabled ``recruitment.trigger: director_triggered``
        profile, except a contract that explicitly forbids automatic offers
        after a Traitor banishment (the frozen uk_s3 v1 contract's
        ``automatic_after_traitor_banishment: false``).
        """
        recruitment = self.mechanics["recruitment"]
        if recruitment.get("enabled") is not True:
            return False
        if recruitment.get("trigger") != "director_triggered":
            return False
        legacy = self.contract.get("recruitment")
        return not (
            isinstance(legacy, Mapping)
            and legacy.get("automatic_after_traitor_banishment") is False
        )

    @property
    def sole_traitor_ultimatum_policy_applies(self) -> bool:
        """Whether the D1 sole-Traitor ultimatum policy may run.

        For a ``director_triggered`` profile that lists the ultimatum but
        forbids the general R3 policy (uk_s3: the series' recruits were both
        sole-Traitor ultimatums). Only the ultimatum is policy-scheduled.
        """
        recruitment = self.mechanics["recruitment"]
        return (
            recruitment.get("enabled") is True
            and recruitment.get("trigger") == "director_triggered"
            and "sole_traitor_ultimatum" in recruitment["modes"]
            and not self.director_recruitment_policy_applies
        )

    @property
    def initial_traitors(self) -> int:
        return int(self.mechanics["roster"]["initial_traitors"])

    @property
    def seer_enabled(self) -> bool:
        return self.mechanics["seer"]["enabled"] is True

    @property
    def prize_beneficiary(self) -> str:
        """``personal`` or ``charity``; payout accounting is the same for both."""
        return self.mechanics["prize"]["beneficiary"]

    def prize_award(self, pot: float, survivors: Sequence[tuple[str, str]]) -> Mapping[str, Any]:
        """Finale payout record (``finale.prize_split`` = traitors else faithful).

        ``survivors`` is ``[(player_id, role_value), ...]``. Any surviving
        Traitors split the pot equally; otherwise the surviving Faithfuls do.
        ``beneficiary`` only labels who the money is for: a ``charity`` award is
        paid to the winners' chosen charities, never as personal winnings.
        """
        traitors = sorted(pid for pid, role in survivors if role == "traitor")
        recipients = traitors or sorted(pid for pid, role in survivors if role == "faithful")
        pot = float(pot)
        share = pot / len(recipients) if recipients else 0.0
        return MappingProxyType(
            {
                "beneficiary": self.prize_beneficiary,
                "currency": self.currency,
                "pot": pot,
                "recipient_ids": tuple(recipients),
                "recipient_role": "traitor" if traitors else "faithful",
                "share_per_recipient": share,
            }
        )

    @property
    def tie_second(self) -> str:
        """Round Table second-deadlock rule: ``random_among_tied`` or ``dagger_chest``."""
        return self.mechanics["banishment"]["tie_second"]

    @property
    def early_recruit_enabled(self) -> bool:
        """True when ``recruitment.modes`` includes ``early_recruit_chooses_murder``."""
        recruitment = self.mechanics["recruitment"]
        return recruitment["enabled"] is True and (
            "early_recruit_chooses_murder" in recruitment["modes"]
        )

    @property
    def duel_enabled(self) -> bool:
        """True when ``recruitment.modes`` includes ``duel`` (UK Celebrity S2)."""
        recruitment = self.mechanics["recruitment"]
        return recruitment["enabled"] is True and "duel" in recruitment["modes"]

    @property
    def accomplice_trial_enabled(self) -> bool:
        """True when ``recruitment.modes`` includes ``accomplice_trial`` (US New Blood)."""
        recruitment = self.mechanics["recruitment"]
        return recruitment["enabled"] is True and "accomplice_trial" in recruitment["modes"]

    @property
    def pardon_enabled(self) -> bool:
        """True when ``banishment.override`` is ``pardon`` (US New Blood)."""
        return self.mechanics["banishment"]["override"] == "pardon"

    @property
    def secret_traitor_enabled(self) -> bool:
        """True when ``twists.enabled`` includes ``secret_traitor`` (UK S4).

        Profile validation ties it to ``murder.mode: shortlist`` and
        ``murder.pool: shortlist_only``: the shortlist runs only while the
        Secret Traitor's power is active, then murder reverts to conclave.
        """
        return "secret_traitor" in self.mechanics["twists"]["enabled"]

    @property
    def round_table_reveal_stops_at_final(self) -> bool:
        """The final Round Table (and the fire) never reveal roles.

        Only for roster-entry seasons: the final Round Table is the one whose
        banishment brings the living roster to ``finale.entry_count``. Both
        stop values in ``ROSTER_ENTRY_REVEAL_STOPS`` share this stop point:
        UK S4's ``final_round_table_and_fire`` and New Blood's
        ``last_banishment_before_endgame`` (the endgame is the fire). uk_s3
        keeps its frozen Seer-gated behaviour.
        """
        return self.finale_entry_by_roster and (
            self.mechanics["banishment"]["role_reveal_stops_at"]
            in ROSTER_ENTRY_REVEAL_STOPS
        )

    def round_table_reveals_role(self, alive_after_banishment: int) -> bool:
        """Whether an ordinary Round Table banishment publicly reveals the role.

        Roles are revealed until the stop point: the banishment that leaves
        ``alive_after_banishment`` at or below ``finale.entry_count`` is silent
        when the reveal stop is a roster-entry stop.
        """
        return not (
            self.round_table_reveal_stops_at_final
            and alive_after_banishment <= self.finale_contract["target_roster"]
        )

    @property
    def traitor_banish_bonus(self) -> Optional[float]:
        """Amount added per revealed pre-finale Traitor banishment, else None."""
        prize = self.mechanics["prize"]
        if "traitor_banish_bonus" not in prize["adjustments"]:
            return None
        return float(prize["traitor_banish_bonus"])

    @property
    def prize_ceiling(self) -> float:
        return float(self.mechanics["prize"]["ceiling"])

    @property
    def finale_entry_by_roster(self) -> bool:
        """True when the fire starts once the living roster reaches entry_count.

        With the Seer enabled (uk_s3) the post-banishment Seer sequence is the
        only finale entry, unchanged. Without a Seer, the engine enters the fire
        when the living roster first reaches ``finale.entry_count``.
        """
        return not self.seer_enabled

    @property
    def finale_contract(self) -> Mapping[str, Any]:
        """The engine finale's roster bounds and terminal policy pack id."""
        finale = self.mechanics["finale"]
        return MappingProxyType(
            {
                "terminal_policy_pack_id": finale["terminal_policy_pack"],
                "minimum_roster": finale["terminal_at"],
                "target_roster": finale["entry_count"],
            }
        )

    @property
    def cursor_identity(self) -> Mapping[str, str]:
        """Ruleset + phase-graph policy identity a lifecycle cursor binds to."""
        policy_id = self.mechanics["lifecycle"]["phase_graph_policy"]
        try:
            policy_version = _GRAPH_POLICY_VERSIONS[policy_id]
        except KeyError as error:
            raise RulesetError(f"unsupported phase graph policy: {policy_id!r}") from error
        return MappingProxyType(
            {
                "ruleset_id": self.ruleset_id,
                "ruleset_version": self.version,
                "graph_policy_id": policy_id,
                "graph_policy_version": policy_version,
            }
        )

    def projection_fields(self) -> Mapping[str, Any]:
        """Additive public world-projection fields for the active ruleset."""
        return MappingProxyType(
            {
                "ruleset_id": self.ruleset_id,
                "ruleset_title": self.title,
                "ruleset_currency": self.currency,
                "ruleset_fidelity": self.fidelity_label,
            }
        )

    def world_projection_fields(self) -> Mapping[str, Any]:
        """``projection_fields()`` plus the prize beneficiary (additive)."""
        return MappingProxyType(
            {
                **self.projection_fields(),
                "ruleset_prize_beneficiary": self.prize_beneficiary,
            }
        )


def resolve_ruleset(
    ruleset_id: str | None = None, *, search_paths: Sequence[str | Path] = ()
) -> ActiveRuleset:
    """Load and validate one ruleset into a frozen ``ActiveRuleset``.

    ``None`` selects the default ``uk_s3``. Fails closed (``RulesetError``) on
    unknown ids or any unexecutable primitive value.
    """
    selected = DEFAULT_RULESET_ID if ruleset_id is None else ruleset_id
    data = _read_ruleset_json(selected, search_paths)
    profile = to_profile(data)
    profile["fidelity"] = compute_fidelity(profile)
    active = ActiveRuleset(contract=_freeze(data), profile=_freeze(profile))
    active.cursor_identity  # fail closed on an unexecutable phase graph policy
    return active


def _ruleset_ids_in(directory: Any) -> list[str]:
    ids = []
    try:
        entries = list(directory.iterdir())
    except (OSError, FileNotFoundError, NotADirectoryError):
        return ids
    for entry in entries:
        name = entry.name
        if name.endswith(".json") and entry.is_file():
            stem = name[: -len(".json")]
            if _RULESET_ID_RE.match(stem):
                ids.append(stem)
    return ids


def list_rulesets(
    *, search_paths: Sequence[str | Path] = ()
) -> list[dict[str, Any]]:
    """Discover rulesets: bundled profiles first, then ``search_paths``.

    Each entry is ``{id, title, territory, series, edition, fidelity, status,
    reasons}``. ``fidelity`` is the computed label. ``status`` is ``runnable``
    (fully validated; ``reasons`` is empty) or ``unrunnable`` (well-formed but
    needs mechanics the engine cannot execute; ``reasons`` lists every
    ``unsupported value ...`` message, and loading it fails closed). Malformed
    files are skipped. Bundled ids win over search-path files with the same id.
    """
    package_root = (__package__ or "traitorsim.core").rsplit(".", 1)[0]
    ids = set(_ruleset_ids_in(resources.files(f"{package_root}.rulesets")))
    for path in search_paths:
        ids.update(_ruleset_ids_in(Path(path)))
    listed = []
    for ruleset_id in sorted(ids):
        try:
            active = resolve_ruleset(ruleset_id, search_paths=search_paths)
        except UnrunnableRulesetError as error:
            profile = _read_unvalidated_json(ruleset_id, search_paths)
            identity = profile["identity"]
            fidelity_label = compute_fidelity(profile)["label"]
            status, reasons = "unrunnable", list(error.reasons)
        except RulesetError:
            continue
        else:
            identity = active.identity
            fidelity_label = active.fidelity_label
            status, reasons = "runnable", []
        listed.append(
            {
                "id": identity["id"],
                "title": identity["title"],
                "territory": identity["territory"],
                "series": identity["series"],
                "edition": identity["edition"],
                "fidelity": fidelity_label,
                "status": status,
                "reasons": reasons,
            }
        )
    return listed

"""Schema-v2 season profiles: identity, provenance, fidelity and the v1 adapter.

A *profile* is the normalized, schema-v2 view of any loaded ruleset::

    {
      "schema_version": 2,
      "identity": {id, version, territory, series, edition, title},
      "mechanics": {<primitive>: {<param>: value}},   # checked by ruleset_primitives
      "provenance": [ {claim, value?, source_url, confidence, note?} ],
      "omitted": [ {mechanic, source_url, confidence, note?} ],
      "fidelity_policy": {"accept_fan_wiki": bool},
    }

The legacy ``uk_s3`` v1 contract is adapted into this shape (see
``adapt_uk_s3_v1``) so both formats pass the same generic validation, fidelity
computation and per-profile assertions.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping

from .ruleset_primitives import (
    PRIMITIVES,
    ROSTER_ENTRY_REVEAL_STOPS,
    PrimitiveError,
    unsupported_reasons,
    validate_mechanics,
)
from .terminal_policies import (
    RoleRevealMode,
    TerminalFamily,
    TerminalPolicyError,
    TerminalTieKind,
    get_admitted_terminal_policy_pack,
)

CONFIDENCE_LEVELS = ("official", "press", "fan-wiki", "inferred", "unknown")
EDITIONS = ("civilian", "celebrity", "spinoff")
_STRONG = {"official", "press"}
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_TERRITORY_RE = re.compile(r"^[A-Z]{2,3}$")
_V2_KEYS = {"schema_version", "identity", "mechanics", "provenance", "omitted", "fidelity_policy"}
_IDENTITY_KEYS = {"id", "version", "territory", "series", "edition", "title"}


class ProfileError(ValueError):
    """Raised when a schema-v2 profile is malformed or not executable."""


class UnrunnableProfileError(ProfileError):
    """A well-formed profile that uses registered but unexecutable values.

    ``reasons`` lists every ``unsupported value ...`` message, in registry
    order. Identity, provenance, omitted and fidelity policy have all been
    validated; only the engine's missing mechanics stop it from loading.
    """

    def __init__(self, reasons: List[str]) -> None:
        self.reasons = tuple(reasons)
        super().__init__("profile is unrunnable: " + "; ".join(self.reasons))


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ProfileError(message)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_url(value: object) -> bool:
    return isinstance(value, str) and value.startswith(("https://", "http://")) and len(value) > 8


# ---------------------------------------------------------------------------
# Generic v2 validation
# ---------------------------------------------------------------------------


def _validate_identity(identity: object) -> None:
    _require(isinstance(identity, Mapping), "identity must be an object")
    assert isinstance(identity, Mapping)
    _require(set(identity) == _IDENTITY_KEYS, f"identity must have exactly {sorted(_IDENTITY_KEYS)}")
    _require(isinstance(identity["id"], str) and bool(_ID_RE.match(identity["id"])), "identity.id is invalid")
    _require(
        isinstance(identity["version"], str) and bool(_VERSION_RE.match(identity["version"])),
        "identity.version must be semver",
    )
    _require(
        isinstance(identity["territory"], str) and bool(_TERRITORY_RE.match(identity["territory"])),
        "identity.territory must be an upper-case territory code",
    )
    _require(_is_int(identity["series"]) and identity["series"] >= 1, "identity.series must be a positive integer")
    _require(identity["edition"] in EDITIONS, f"identity.edition must be one of {EDITIONS}")
    _require(isinstance(identity["title"], str) and bool(identity["title"].strip()), "identity.title is required")


def _param_value(mechanics: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    primitive, _, param = path.partition(".")
    section = mechanics.get(primitive)
    if not isinstance(section, Mapping) or param not in section:
        return False, None
    return True, section[param]


def _validate_provenance(claims: object, mechanics: Mapping[str, Any]) -> None:
    _require(isinstance(claims, (list, tuple)), "provenance must be a list of claims")
    assert isinstance(claims, (list, tuple))
    _require(len(claims) > 0, "provenance cannot be empty")
    for index, claim in enumerate(claims):
        where = f"provenance[{index}]"
        _require(isinstance(claim, Mapping), f"{where} must be an object")
        unknown = set(claim) - {"claim", "value", "source_url", "confidence", "note"}
        _require(not unknown, f"{where} has unknown fields {sorted(unknown)}")
        name = claim.get("claim")
        _require(isinstance(name, str) and bool(name), f"{where}.claim is required")
        _require(_is_url(claim.get("source_url")), f"{where}.source_url must be an http(s) URL")
        _require(
            claim.get("confidence") in CONFIDENCE_LEVELS,
            f"{where}.confidence must be one of {CONFIDENCE_LEVELS}",
        )
        primitive, dot, rest = name.partition(".")
        if dot and primitive in PRIMITIVES:
            # ``primitive.param:detail`` cites one sub-detail of an executed
            # parameter (e.g. an inferred choice the sources are silent on).
            param, colon, detail = rest.partition(":")
            _require(param in PRIMITIVES[primitive].params, f"{where} cites unregistered parameter {name!r}")
            _require(not colon or bool(detail), f"{where} has an empty detail name")
            _require(not colon or "value" not in claim, f"{where} detail claims carry no value")
            present, value = _param_value(mechanics, f"{primitive}.{param}")
            if present and "value" in claim and not colon:
                expected = list(value) if isinstance(value, tuple) else value
                cited = list(claim["value"]) if isinstance(claim["value"], tuple) else claim["value"]
                _require(
                    type(expected) is type(cited) and expected == cited,
                    f"{where} value {claim['value']!r} contradicts profile {name}={value!r}",
                )


def _validate_omitted(omitted: object) -> None:
    _require(isinstance(omitted, (list, tuple)), "omitted must be a list")
    assert isinstance(omitted, (list, tuple))
    for index, entry in enumerate(omitted):
        where = f"omitted[{index}]"
        _require(isinstance(entry, Mapping), f"{where} must be an object")
        unknown = set(entry) - {"mechanic", "source_url", "confidence", "note"}
        _require(not unknown, f"{where} has unknown fields {sorted(unknown)}")
        _require(isinstance(entry.get("mechanic"), str) and bool(entry["mechanic"]), f"{where}.mechanic is required")
        _require(_is_url(entry.get("source_url")), f"{where}.source_url must be an http(s) URL")
        _require(entry.get("confidence") in CONFIDENCE_LEVELS, f"{where}.confidence is invalid")


def _validate_cross_fields(mechanics: Mapping[str, Any]) -> None:
    roster = mechanics["roster"]
    size, traitors = roster["size"], roster["initial_traitors"]
    _require(traitors < size, "roster.initial_traitors must leave at least one Faithful")
    prize = mechanics["prize"]
    _require(prize["minimum"] <= prize["ceiling"], "prize.minimum cannot exceed prize.ceiling")
    bonus_listed = "traitor_banish_bonus" in prize["adjustments"]
    _require(
        bonus_listed == ("traitor_banish_bonus" in prize),
        "prize.traitor_banish_bonus is declared exactly when adjustments lists traitor_banish_bonus",
    )
    _require(
        not bonus_listed or prize["traitor_banish_bonus"] > 0,
        "prize.traitor_banish_bonus must be positive",
    )
    shield = mechanics["shield"]
    _require(shield["max_holders"] <= size, "shield.max_holders cannot exceed roster.size")
    dagger = mechanics["dagger"]
    if dagger["enabled"] is False:
        _require(set(dagger) == {"enabled"}, "a disabled dagger cannot declare parameters")
    seer = mechanics["seer"]
    if seer["enabled"] is True:
        missing = sorted(set(PRIMITIVES["seer"].params) - set(seer))
        _require(not missing, f"enabled seer is missing parameters {missing}")
    else:
        _require(set(seer) == {"enabled"}, "a disabled seer cannot declare parameters")
    recruitment = mechanics["recruitment"]
    if recruitment["enabled"] is True:
        missing = sorted(set(PRIMITIVES["recruitment"].params) - set(recruitment))
        _require(not missing, f"enabled recruitment is missing parameters {missing}")
        _require(len(recruitment["modes"]) > 0, "enabled recruitment needs at least one mode")
    else:
        _require(set(recruitment) == {"enabled"}, "disabled recruitment cannot declare parameters")
    depletion = mechanics["early_traitor_depletion"]
    ultimatum = recruitment["enabled"] is True and "sole_traitor_ultimatum" in recruitment["modes"]
    _require(
        (depletion["sole_traitor"] == "director_ultimatum_available") == ultimatum,
        "early_traitor_depletion.sole_traitor must match recruitment ultimatum availability",
    )

    # UK S4: ``shortlist`` / ``shortlist_only`` is the Secret Traitor's
    # per-phase murder mode (conclave again once her power ends), so the three
    # values only execute together, and she needs at least one regular Traitor.
    murder = mechanics["murder"]
    secret_traitor = "secret_traitor" in mechanics["twists"]["enabled"]
    _require(
        (murder["mode"] == "shortlist") == (murder["pool"] == "shortlist_only") == secret_traitor,
        "murder.mode shortlist, murder.pool shortlist_only and twists secret_traitor go together",
    )
    _require(
        not secret_traitor or traitors >= 2,
        "secret_traitor needs at least two starting Traitors",
    )
    # Pair and early-recruit murders run a conclave of every living (original)
    # Traitor with earlier proposals shown to later proposers, which would name
    # an active Secret Traitor to the regulars. Not modelled together.
    conclave_recruit_modes = sorted(
        {"duel", "accomplice_trial", "early_recruit_chooses_murder"}
        & set(recruitment.get("modes", ()) if recruitment["enabled"] is True else ())
    )
    _require(
        not secret_traitor or not conclave_recruit_modes,
        f"secret_traitor cannot be combined with recruitment.modes {conclave_recruit_modes}",
    )

    finale = mechanics["finale"]
    # The fire is entered by the roster dropping to the entry count, so the
    # game must start above it (an opening-day fire is not modelled).
    _require(finale["entry_count"] < size, "finale.entry_count must be below roster.size")
    _require(finale["terminal_at"] < finale["entry_count"], "finale.terminal_at must be below entry_count")
    pack_id = finale["terminal_policy_pack"]
    try:
        pack = get_admitted_terminal_policy_pack(pack_id)
        pack.validate()
    except TerminalPolicyError as error:
        raise ProfileError(f"unknown or unvalidated terminal policy pack: {pack_id!r}") from error
    _require(
        pack.family.family is TerminalFamily.VOTE_OR_END and pack.family.validated is True,
        "finale.mechanism vote_to_end requires a validated vote-or-end terminal policy pack",
    )
    # The vote-or-end outcome rules are roster-size agnostic. A layout that
    # reflows its seats (the UK seated fire circle) seats any finalist count;
    # a fixed-station layout must match the entry count exactly.
    _require(
        pack.layout.settle_reflow_allowed is True
        or pack.layout.active_finalists == finale["entry_count"],
        "finale.entry_count must match the terminal policy pack layout",
    )
    _require(
        (pack.role_reveal.mode is RoleRevealMode.NONE) == (finale["role_reveal"] is False),
        "finale.role_reveal must match the terminal policy pack",
    )
    banishment = mechanics["banishment"]
    # Both executable second-tie rules share the pack's first step (tied-target
    # runoff). ``dagger_chest`` resolves Round Table deadlocks only; fire ties
    # keep the pack's runoff-then-deterministic-draw.
    _require(
        pack.tie is not None
        and pack.tie.kind is TerminalTieKind.UK_TIED_TARGET_RUNOFF_THEN_DETERMINISTIC_DRAW
        and banishment["tie_first"] == "runoff_tied_only"
        and banishment["tie_second"] in ("random_among_tied", "dagger_chest")
        and pack.tie.allow_random_loss is False,
        "banishment tie policy must match the terminal policy pack tie policy",
    )
    _require(
        banishment["role_reveal_stops_at"] not in ROSTER_ENTRY_REVEAL_STOPS or finale["role_reveal"] is False,
        "role reveal that stops at the final round table forbids finale role reveal",
    )
    # Only uk_s3's frozen v1 contract runs final_round_table_and_fire with the
    # Seer-gated entry; the New Blood stop point needs roster-driven entry.
    _require(
        banishment["role_reveal_stops_at"] != "last_banishment_before_endgame" or seer["enabled"] is False,
        "last_banishment_before_endgame needs roster-driven finale entry (seer disabled)",
    )
    # The pardon is spent or expires at roster-driven fire entry; the
    # Seer-gated (uk_s3) entry runs the Seer sequence after the banishment the
    # pardon would undo, so the two are not modelled together.
    _require(
        banishment["override"] != "pardon" or seer["enabled"] is False,
        "banishment.override pardon needs roster-driven finale entry (seer disabled)",
    )


def validate_profile(profile: object) -> None:
    """Generic schema-v2 validation; fail closed on any unexecutable value.

    Structural errors and unknown values raise ``ProfileError`` at once. A
    profile whose only problems are registered-but-unsupported values is fully
    validated otherwise and then raises ``UnrunnableProfileError`` with every
    reason. Cross-field checks and profile assertions assume executable values,
    so they run only when nothing is unsupported.
    """
    _require(isinstance(profile, Mapping), "profile root must be an object")
    assert isinstance(profile, Mapping)
    _require(
        type(profile.get("schema_version")) is int and profile["schema_version"] == 2,
        "schema_version must be integer 2",
    )
    unknown = set(profile) - _V2_KEYS
    _require(not unknown, f"profile has unknown top-level fields {sorted(unknown)}")
    missing = (_V2_KEYS - {"omitted"}) - set(profile)
    _require(not missing, f"profile is missing {sorted(missing)}")
    _validate_identity(profile["identity"])
    blockers: List[str] = []
    try:
        validate_mechanics(profile["mechanics"], unsupported=blockers)
    except PrimitiveError as error:
        raise ProfileError(str(error)) from error
    if not blockers:
        _validate_cross_fields(profile["mechanics"])
        assertion = PROFILE_ASSERTIONS.get(profile["identity"]["id"])
        if assertion is not None:
            assertion(profile)
    _validate_provenance(profile["provenance"], profile["mechanics"])
    _validate_omitted(profile.get("omitted", []))
    policy = profile["fidelity_policy"]
    _require(
        isinstance(policy, Mapping)
        and set(policy) == {"accept_fan_wiki"}
        and isinstance(policy["accept_fan_wiki"], bool),
        "fidelity_policy must be {accept_fan_wiki: bool}",
    )
    if blockers:
        raise UnrunnableProfileError(blockers)


# ---------------------------------------------------------------------------
# Fidelity
# ---------------------------------------------------------------------------


def executed_parameters(mechanics: Mapping[str, Any]) -> List[str]:
    """Parameters the engine executes (disabled primitives execute only ``enabled``)."""
    paths: List[str] = []
    for name, primitive in PRIMITIVES.items():
        section = mechanics.get(name, {})
        for param in primitive.params:
            if param in section:
                paths.append(f"{name}.{param}")
    return paths


def compute_fidelity(profile: Mapping[str, Any]) -> Dict[str, Any]:
    """Return ``{"label": faithful|approximate, "gaps": [...], "rules": [...]}``.

    A parameter whose value the engine cannot execute (an unrunnable profile)
    is always a gap (``unsupported by engine``), never a rule.
    A parameter counts as a sourced *rule* only via official/press claims, or
    fan-wiki claims when the profile's ``fidelity_policy.accept_fan_wiki`` is
    true. ``inferred`` and ``unknown`` claims are never rules; they are gaps.
    """
    accept_fan_wiki = bool(profile["fidelity_policy"]["accept_fan_wiki"])
    accepted = _STRONG | ({"fan-wiki"} if accept_fan_wiki else set())
    order = {level: rank for rank, level in enumerate(CONFIDENCE_LEVELS)}
    by_claim: Dict[str, List[str]] = {}
    for claim in profile["provenance"]:
        by_claim.setdefault(claim["claim"], []).append(claim["confidence"])

    gaps: List[Dict[str, str]] = []
    rules: List[str] = []
    for path in executed_parameters(profile["mechanics"]):
        _, value = _param_value(profile["mechanics"], path)
        if unsupported_reasons(path, value):
            # Sourced or not, the engine cannot execute it: never a rule.
            gaps.append({"parameter": path, "reason": "unsupported by engine"})
            continue
        levels = by_claim.get(path)
        if not levels:
            gaps.append({"parameter": path, "reason": "unsourced"})
            continue
        best = min(levels, key=order.__getitem__)
        if best in accepted:
            rules.append(path)
        elif best == "fan-wiki":
            gaps.append({"parameter": path, "reason": "fan-wiki not accepted"})
        else:
            gaps.append({"parameter": path, "reason": f"confidence {best}"})
    # Detail claims (``primitive.param:detail``) on executed parameters: any
    # detail not backed by an accepted confidence is its own gap, so an
    # inferred interpretation of a sourced mechanic stays visible.
    executed = set(executed_parameters(profile["mechanics"]))
    for name, levels in by_claim.items():
        parent, colon, _ = name.partition(":")
        if not colon or parent not in executed:
            continue
        best = min(levels, key=order.__getitem__)
        if best in accepted:
            continue
        reason = "fan-wiki not accepted" if best == "fan-wiki" else f"confidence {best}"
        gaps.append({"parameter": name, "reason": reason})
    for entry in profile.get("omitted", ()):
        if entry["confidence"] != "unknown":
            gaps.append({"parameter": entry["mechanic"], "reason": "season mechanic not modelled"})
    return {
        "label": "faithful" if not gaps else "approximate",
        "accept_fan_wiki": accept_fan_wiki,
        "rules": rules,
        "gaps": gaps,
    }


# ---------------------------------------------------------------------------
# Profile-level assertions (season invariants, not global rules)
# ---------------------------------------------------------------------------


def _assert_uk_s3(profile: Mapping[str, Any]) -> None:
    identity = profile["identity"]
    mechanics = profile["mechanics"]
    _require(
        (identity["territory"], identity["series"], identity["edition"]) == ("UK", 3, "civilian"),
        "uk_s3 identity is fixed to UK civilian series 3",
    )
    roster = mechanics["roster"]
    _require(roster["size"] == 22 and roster["initial_traitors"] == 3, "uk_s3 roster identity is fixed")
    _require(mechanics["prize"]["currency"] == "GBP", "uk_s3 currency must be GBP")
    _require(mechanics["prize"]["ceiling"] == 120000, "uk_s3 prize bounds are inconsistent")
    _require(
        mechanics["finale"]["terminal_policy_pack"] == "uk_s3_vote_or_end",
        "uk_s3 finale terminal policy pack must be 'uk_s3_vote_or_end'",
    )


PROFILE_ASSERTIONS = {"uk_s3": _assert_uk_s3}


# ---------------------------------------------------------------------------
# v1 -> v2 adapter for the legacy uk_s3 contract
# ---------------------------------------------------------------------------

_BBC_HOW = "https://www.bbc.co.uk/programmes/articles/2xRtJpWRbKcwPdXs7bZnxxH/the-traitors-how-the-show-works"
_BBC_MEDIA = "https://www.bbc.co.uk/mediacentre/mediapacks/the-traitors-series-3-claudia-winkleman"
_BBC_NEWS = "https://www.bbc.com/news/articles/c8xqgr44nd7o"
_WIKI_UK = "https://en.wikipedia.org/wiki/The_Traitors_(British_TV_series)"
_FANDOM_S3 = "https://thetraitors.fandom.com/wiki/The_Traitors_(UK)/Series_3"
_FANDOM_RECRUIT = "https://thetraitors.fandom.com/wiki/Recruitment"

# Sourced from traitorsim-research/season-rules-2026-11/uk-s03.yaml. Wikipedia
# claims are tagged fan-wiki per that pack's schema; never promoted.
_UK_S3_CLAIMS = (
    ("identity.series", 3, _BBC_MEDIA, "official", "BBC One Series 3 media pack"),
    ("roster.size", 22, _WIKI_UK, "fan-wiki", "25 cast incl. 3 train volunteers; 22 active at the castle start"),
    ("roster.initial_traitors", 3, _WIKI_UK, "fan-wiki", "Armani, Linda and Minah"),
    ("roster.late_arrivals", "resolved_before_active_roster", _FANDOM_S3, "fan-wiki", "train volunteers re-enter via episode 4 mission; modelled before the cursor"),
    ("roster.traitor_count_disclosed", False, _WIKI_UK, "fan-wiki", "Faithfuls do not know the number of Traitors"),
    ("prize.currency", "GBP", _BBC_MEDIA, "official", None),
    ("prize.ceiling", 120000, _BBC_MEDIA, "official", "format cap; the series table lists out of 129950 (conflict recorded)"),
    ("prize.minimum", 0, _BBC_HOW, "inferred", "a pot cannot be negative"),
    ("prize.beneficiary", "personal", _BBC_HOW, "official", None),
    ("prize.adjustments", [], _FANDOM_S3, "inferred", "train forfeit is not executed; see omitted"),
    ("shield.enabled", True, _BBC_HOW, "official", None),
    ("shield.source", "mission", _BBC_HOW, "official", "shields are won at missions"),
    ("shield.protects", "murder_only", _BBC_HOW, "official", "immunity from murder, not banishment"),
    ("shield.duration", "designated_murder_cycle", _BBC_HOW, "inferred", "BBC describes immunity from being murdered, not a multi-night shield"),
    ("shield.visibility", "per_grant", _WIKI_UK, "fan-wiki", "holder may keep it secret; some missions make it obvious"),
    ("shield.transferable", False, _FANDOM_S3, "fan-wiki", "returnee shield pass is not executed; see omitted"),
    ("shield.failed_murder", "no_elimination", _BBC_HOW, "unknown", "BBC page does not say a shield hit cancels the night"),
    ("shield.special", "none", _FANDOM_S3, "inferred", None),
    ("dagger.enabled", False, _FANDOM_S3, "fan-wiki", "no dagger in the series 3 twist list"),
    ("seer.enabled", True, _BBC_NEWS, "official", "UK Series 3 Seer"),
    ("seer.source", "mission_biggest_personal_bank", _WIKI_UK, "fan-wiki", "biggest personal bank in the episode 11 mission"),
    ("seer.timing", "after_banishment_before_final_round_table", _WIKI_UK, "fan-wiki", None),
    ("seer.uses", 1, _WIKI_UK, "fan-wiki", None),
    ("seer.reveal", "private_true_role_to_seer", _WIKI_UK, "fan-wiki", "target must reveal their identity"),
    ("seer.seer_revealed_to_target", False, _WIKI_UK, "fan-wiki", None),
    ("seer.post_reveal_murder", "none_final_sequence", _WIKI_UK, "inferred", "late-game murder stopping is represented only where the Seer sequence establishes it"),
    ("recruitment.enabled", True, _BBC_HOW, "official", None),
    ("recruitment.trigger", "director_triggered", _BBC_HOW, "inferred", "engine schedules recruitment by director directive"),
    ("recruitment.modes", ["standard_offer", "sole_traitor_ultimatum"], _WIKI_UK, "fan-wiki", None),
    ("recruitment.standard_refusal", "remains_faithful_no_murder", _FANDOM_RECRUIT, "fan-wiki", "Fandom: failed UK recruitment wastes the night"),
    ("recruitment.standard_replaces_murder", True, _BBC_HOW, "official", "Traitors may recruit instead of murdering"),
    ("recruitment.ultimatum_refusal", "immediate_murder", _WIKI_UK, "fan-wiki", None),
    ("recruitment.ultimatum_accept_night", "pair_may_murder_another_immediately", _WIKI_UK, "fan-wiki", None),
    ("recruitment.role_transition", "on_acceptance", _BBC_HOW, "inferred", None),
    ("recruitment.recruit_meets_traitors", "immediately", _WIKI_UK, "inferred", None),
    ("murder.mode", "conclave", _BBC_HOW, "official", "usual one-Faithful murder"),
    ("murder.variants", [], _FANDOM_S3, "inferred", "statue block and death match are not executed; see omitted"),
    ("murder.reveal_delay", "breakfast", _BBC_HOW, "official", None),
    ("murder.pool", "alive_faithful", _BBC_HOW, "official", None),
    ("murder.traitors_know_teammates", True, _BBC_HOW, "official", None),
    ("banishment.vote", "private_then_sequential_reveal", _BBC_HOW, "official", None),
    ("banishment.tie_first", "runoff_tied_only", _WIKI_UK, "fan-wiki", None),
    ("banishment.tie_second", "random_among_tied", _WIKI_UK, "fan-wiki", "draw method not stated"),
    ("banishment.role_reveal", "revealed_until_stop_point", _BBC_HOW, "official", None),
    ("banishment.role_reveal_stops_at", "final_round_table_and_fire", _WIKI_UK, "fan-wiki", "from series 3"),
    ("banishment.override", "none", _WIKI_UK, "inferred", None),
    ("early_traitor_depletion.sole_traitor", "director_ultimatum_available", _WIKI_UK, "fan-wiki", "ultimatum when one Traitor remains, except the last episode"),
    ("early_traitor_depletion.all_traitors_gone", "continue_without_murder", _BBC_HOW, "inferred", None),
    ("early_traitor_depletion.majority_autowin", False, _BBC_HOW, "official", None),
    ("finale.entry_count", 4, _WIKI_UK, "fan-wiki", "typically four"),
    ("finale.entry_murder", False, _WIKI_UK, "inferred", None),
    ("finale.mechanism", "vote_to_end", _BBC_HOW, "official", None),
    ("finale.end_vote", "unanimous", _BBC_HOW, "official", None),
    ("finale.continue_aggregation", "any_banish_again", _WIKI_UK, "fan-wiki", None),
    ("finale.terminal_at", 2, _WIKI_UK, "fan-wiki", None),
    ("finale.banish_vote", "private_then_sequential_reveal", _WIKI_UK, "inferred", None),
    ("finale.role_reveal", False, _WIKI_UK, "fan-wiki", "fire banishments do not reveal roles from series 3"),
    ("finale.prize_split", "traitors_split_equally_else_faithful_split_equally", _BBC_HOW, "official", None),
    ("finale.dilemma", "none", _WIKI_UK, "unknown", "uk-s03.yaml endgame.dilemma is unknown: the format page has no Share/Steal"),
    ("finale.terminal_policy_pack", "uk_s3_vote_or_end", _WIKI_UK, "inferred", "project terminal policy pack"),
    ("lifecycle.phase_graph_policy", "uk_s3_lifecycle", _BBC_HOW, "inferred", "project phase graph"),
    ("lifecycle.day_1_round_table", False, _FANDOM_S3, "fan-wiki", None),
    ("missions.shared_prize_building", True, _BBC_HOW, "official", None),
    ("missions.role_conditioned_sabotage", False, _BBC_HOW, "inferred", None),
    ("twists.enabled", [], _FANDOM_S3, "inferred", None),
    # D1 detail claims (carry no value): host-only director boundary policies.
    ("seer.source:director_policy", None, _WIKI_UK, "inferred", "D1 engine policy: unless --seer-mission-day is set, the host schedules the one Seer mission on the first mission day with at most finale.entry_count + 1 alive (the show's episode-11 mission, one round before the final Round Table; the roster trigger is inferred). Candidate: highest individual mission score, then player ID. If it cannot vest, the fire opens by roster. GameConfig.director_seer_policy=False disables it"),
    ("early_traitor_depletion.sole_traitor:director_policy", None, _WIKI_UK, "fan-wiki", "D1 engine policy: after a revealed Traitor banishment that leaves exactly one Traitor (never in the finale), the host schedules the sole-Traitor ultimatum that night; the Traitor nominates the target. The general seduction stays explicit-only. GameConfig.director_sole_traitor_ultimatum_policy=False disables it"),
)

_UK_S3_OMITTED = (
    ("prize.adjustments:train_forfeit", _FANDOM_S3, "fan-wiki", "up to 10000 per carriage minus 1000 per minute"),
    ("shield.transferable:returnee_pass", _FANDOM_S3, "fan-wiki", "re-entering volunteers could pass a shield"),
    ("murder.variants:blocked_by_mission", _FANDOM_S3, "fan-wiki", "episode 2 statue blocks the murder"),
    ("murder.variants:death_match", _FANDOM_S3, "fan-wiki", "four names, life cards"),
)


def _claim(row: tuple) -> Dict[str, Any]:
    name, value, url, confidence, note = row
    claim: Dict[str, Any] = {"claim": name, "value": value, "source_url": url, "confidence": confidence}
    if ":" in name:
        claim.pop("value")  # detail claims carry no value
    if note:
        claim["note"] = note
    return claim


def adapt_uk_s3_v1(contract: Mapping[str, Any]) -> Dict[str, Any]:
    """Map an already-validated uk_s3 v1 contract onto the schema-v2 profile."""
    identity = contract["identity"]
    roster = contract["roster"]
    prize = contract["prize"]
    shields = contract["shields"]
    seer = contract["seer"]
    finale = contract["finale"]
    round_table = contract["round_table"]
    return {
        "schema_version": 2,
        "identity": {
            "id": identity["id"],
            "version": identity["version"],
            "territory": identity["territory"],
            "series": identity["series"],
            "edition": "civilian",
            "title": "The Traitors UK Series 3",
        },
        "mechanics": {
            "roster": {
                "size": roster["active_contestants"],
                "initial_traitors": roster["initial_traitors"],
                "late_arrivals": "resolved_before_active_roster",
                "traitor_count_disclosed": False,
            },
            "prize": {
                "currency": prize["currency"],
                "minimum": prize["minimum"],
                "ceiling": prize["ceiling"],
                "beneficiary": "personal",
                "adjustments": [],
            },
            "shield": {
                "enabled": True,
                "source": "mission",
                "protects": "murder_only",
                "duration": "designated_murder_cycle",
                "visibility": shields["visibility"],
                "transferable": False,
                "failed_murder": "no_elimination",
                "max_holders": shields["holders"]["maximum"],
                "special": "none",
            },
            "dagger": {"enabled": contract["capabilities"]["dagger"]["enabled"]},
            "seer": {
                "enabled": seer["enabled"],
                "source": "mission_biggest_personal_bank",
                "timing": "after_banishment_before_final_round_table",
                "uses": seer["uses"],
                "reveal": "private_true_role_to_seer",
                "seer_revealed_to_target": False,
                "post_reveal_murder": "none_final_sequence",
            },
            "recruitment": {
                "enabled": True,
                "trigger": "director_triggered",
                "modes": ["standard_offer", "sole_traitor_ultimatum"],
                "standard_refusal": "remains_faithful_no_murder",
                "standard_replaces_murder": contract["recruitment"]["standard"]["ordinary_murder_replaced"],
                "ultimatum_refusal": "immediate_murder",
                "ultimatum_accept_night": "pair_may_murder_another_immediately",
                "role_transition": contract["recruitment"]["role_transition_timing"],
                "recruit_meets_traitors": "immediately",
            },
            "murder": {
                "mode": "conclave",
                "variants": [],
                "reveal_delay": "breakfast",
                "pool": "alive_faithful",
                "traitors_know_teammates": contract["murder"]["traitors_know_teammates"],
            },
            "banishment": {
                "vote": "private_then_sequential_reveal",
                "tie_first": "runoff_tied_only",
                "tie_second": "random_among_tied",
                "role_reveal": "revealed_until_stop_point",
                "role_reveal_stops_at": "final_round_table_and_fire",
                "override": "none",
            },
            "early_traitor_depletion": {
                "sole_traitor": "director_ultimatum_available",
                "all_traitors_gone": "continue_without_murder",
                "majority_autowin": False,
            },
            "finale": {
                "entry_count": finale["target_roster"],
                "entry_murder": finale["murder_allowed"],
                "mechanism": "vote_to_end",
                "end_vote": "unanimous",
                "continue_aggregation": "any_banish_again",
                "terminal_at": finale["minimum_roster"],
                "banish_vote": "private_then_sequential_reveal",
                "role_reveal": finale["banishment_role_reveal"] or round_table["final_stage_banishment_role_reveal"],
                "prize_split": "traitors_split_equally_else_faithful_split_equally",
                "dilemma": "none",
                "terminal_policy_pack": finale["terminal_policy_pack_id"],
            },
            "lifecycle": {
                "phase_graph_policy": contract["phase_graph"]["policy_id"],
                "day_1_round_table": contract["opening"]["day_1_round_table"],
            },
            "missions": {
                "shared_prize_building": contract["missions"]["shared_prize_building"],
                "role_conditioned_sabotage": contract["missions"]["role_conditioned_sabotage"],
            },
            "twists": {"enabled": []},
        },
        "provenance": [_claim(row) for row in _UK_S3_CLAIMS],
        "omitted": [
            {"mechanic": m, "source_url": u, "confidence": c, "note": n} for m, u, c, n in _UK_S3_OMITTED
        ],
        "fidelity_policy": {"accept_fan_wiki": True},
    }

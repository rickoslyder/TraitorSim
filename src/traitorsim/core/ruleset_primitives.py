"""Registry of parameterized mechanic primitives for schema-v2 season profiles.

Every primitive parameter value is either ``supported`` (the current engine
executes it) or explicitly ``unsupported`` (registered vocabulary sourced from
the season research catalogue, but not executable yet). A profile that uses an
unsupported or unregistered value is rejected at load time.

The vocabulary is derived from
``traitorsim-research/season-rules-2026-11/mechanics-catalogue.md``. Only
values the engine already implements are marked supported; adding a supported
value requires an engine change plus tests, not just a registry edit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Optional, Tuple

Scalar = Any  # str | bool | int


class PrimitiveError(ValueError):
    """Raised when a mechanics section does not match the primitive registry."""


def _same(value: object, candidate: object) -> bool:
    # bool is an int subclass; never let True match 1.
    return type(value) is type(candidate) and value == candidate


def _render(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


@dataclass(frozen=True)
class EnumParam:
    """A closed vocabulary of scalar values."""

    supported: Tuple[Scalar, ...]
    unsupported: Tuple[Scalar, ...] = ()
    description: str = ""

    def __post_init__(self) -> None:
        for value in self.supported:
            if any(_same(value, other) for other in self.unsupported):
                raise PrimitiveError(f"value {value!r} is both supported and unsupported")

    def is_supported(self, value: object) -> bool:
        return any(_same(value, candidate) for candidate in self.supported)

    def is_unsupported(self, value: object) -> bool:
        return any(_same(value, candidate) for candidate in self.unsupported)

    def check(self, value: object, path: str, unsupported: Optional[list] = None) -> None:
        if self.is_supported(value):
            return
        if self.is_unsupported(value):
            message = (
                f"unsupported value {value!r} for {path}: registered vocabulary "
                "that the engine cannot execute"
            )
            if unsupported is not None:
                unsupported.append(message)
                return
            raise PrimitiveError(message)
        raise PrimitiveError(f"unknown value {value!r} for {path}")

    def supported_text(self) -> str:
        return ", ".join(_render(v) for v in self.supported) or "-"

    def unsupported_text(self) -> str:
        return ", ".join(_render(v) for v in self.unsupported) or "-"


@dataclass(frozen=True)
class IntParam:
    """An integer within inclusive bounds (bounds are engine-executable range)."""

    minimum: int
    maximum: Optional[int] = None
    description: str = ""

    def check(self, value: object, path: str, unsupported: Optional[list] = None) -> None:
        if not isinstance(value, int) or isinstance(value, bool):
            raise PrimitiveError(f"{path} must be an integer")
        if value < self.minimum or (self.maximum is not None and value > self.maximum):
            raise PrimitiveError(
                f"unsupported value {value!r} for {path}: outside {self.supported_text()}"
            )

    def supported_text(self) -> str:
        upper = "" if self.maximum is None else str(self.maximum)
        return f"integer {self.minimum}..{upper}" if upper else f"integer >= {self.minimum}"

    def unsupported_text(self) -> str:
        return "-"


@dataclass(frozen=True)
class NumberParam:
    """A finite non-negative number."""

    minimum: float = 0
    description: str = ""

    def check(self, value: object, path: str, unsupported: Optional[list] = None) -> None:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise PrimitiveError(f"{path} must be numeric")
        if value != value or value in (float("inf"), float("-inf")):
            raise PrimitiveError(f"{path} must be finite")
        if value < self.minimum:
            raise PrimitiveError(f"{path} cannot be below {self.minimum}")

    def supported_text(self) -> str:
        return f"number >= {self.minimum:g}"

    def unsupported_text(self) -> str:
        return "-"


@dataclass(frozen=True)
class ListParam:
    """A list of unique enum values (empty list allowed)."""

    element: EnumParam
    description: str = ""

    def check(self, value: object, path: str, unsupported: Optional[list] = None) -> None:
        if not isinstance(value, (list, tuple)):
            raise PrimitiveError(f"{path} must be an array")
        seen: list = []
        for index, item in enumerate(value):
            self.element.check(item, f"{path}[{index}]", unsupported)
            if any(_same(item, other) for other in seen):
                raise PrimitiveError(f"{path} contains duplicate value {item!r}")
            seen.append(item)

    def supported_text(self) -> str:
        return "list of: " + self.element.supported_text() + " (empty allowed)"

    def unsupported_text(self) -> str:
        return self.element.unsupported_text()


Param = EnumParam | IntParam | NumberParam | ListParam


@dataclass(frozen=True)
class Primitive:
    name: str
    params: Mapping[str, Param]
    optional: Tuple[str, ...] = ()
    description: str = ""

    def validate(self, section: object, path: str, unsupported: Optional[list] = None) -> None:
        if not isinstance(section, Mapping):
            raise PrimitiveError(f"{path} must be an object")
        unknown = sorted(set(section) - set(self.params))
        if unknown:
            raise PrimitiveError(f"{path} has unregistered parameters: {unknown}")
        missing = sorted(
            name for name in self.params if name not in self.optional and name not in section
        )
        if missing:
            raise PrimitiveError(f"{path} is missing required parameters: {missing}")
        for name, value in section.items():
            self.params[name].check(value, f"{path}.{name}", unsupported)


def _enum(supported: Iterable[Scalar], unsupported: Iterable[Scalar] = (), d: str = "") -> EnumParam:
    return EnumParam(tuple(supported), tuple(unsupported), d)


# Reveal stops whose stop point is the Round Table banishment that brings the
# living roster to ``finale.entry_count``: that banishment and every fire
# banishment are silent. UK S4 states it as "final round table and fire", New
# Blood as "the last banishment before the endgame"; the endgame is the fire.
ROSTER_ENTRY_REVEAL_STOPS: Tuple[str, ...] = (
    "final_round_table_and_fire",
    "last_banishment_before_endgame",
)


_NOT_EXECUTABLE_TWISTS = (
    "fake_start",
    "intruder",
    "role_choice",
    "pardon",
    "questioning",
    "gag",
    "advisory_panel",
    "known_traitor_count",
    "secret_relationship_mechanic",
    "optional_banishment_night",
)


_PRIMITIVE_LIST = (
    Primitive(
        "roster",
        {
            "size": IntParam(4, description="active contestants when the cursor starts"),
            "initial_traitors": IntParam(1),
            "late_arrivals": _enum(
                ("none", "resolved_before_active_roster"),
                ("fake_start_reentry", "intruder_mid_round_table", "intruder_mission", "exile_swap"),
            ),
            "traitor_count_disclosed": _enum((False,), (True,)),
        },
    ),
    Primitive(
        "prize",
        {
            "currency": _enum(("GBP", "EUR", "USD", "AUD", "NZD", "CAD"), ("silver_bars",)),
            "minimum": NumberParam(0),
            "ceiling": NumberParam(0),
            "beneficiary": _enum(("personal", "charity")),
            "adjustments": ListParam(
                _enum(
                    ("traitor_banish_bonus",),
                    (
                        "traitor_secret_mission",
                        "optional_banishment_night",
                        "bribe_to_leave",
                        "personal_take_offer",
                        "shield_purchase",
                        "shield_bid",
                        "train_forfeit",
                    ),
                )
            ),
            # Amount per pre-finale Traitor banishment; declared exactly when
            # ``adjustments`` lists ``traitor_banish_bonus``.
            "traitor_banish_bonus": NumberParam(0),
        },
        optional=("traitor_banish_bonus",),
    ),
    Primitive(
        "shield",
        {
            "enabled": _enum((True, False)),
            "source": _enum(
                ("mission",),
                ("armoury", "challenge", "vote", "purchase", "traitors_gift", "volunteer_bid"),
            ),
            "protects": _enum(("murder_only",), ("murder_and_next_banishment",)),
            "duration": _enum(("designated_murder_cycle",), ("next_murder_and_next_banishment",)),
            "visibility": _enum(("per_grant",), ()),
            "transferable": _enum((False,), ("must_pass", "may_gift")),
            "failed_murder": _enum(("no_elimination",), ()),
            "max_holders": IntParam(0),
            "special": _enum(
                ("none",),
                (
                    "sacrifice_banks_money",
                    "nobody_takes_one_blocks_murder",
                    "wrong_action_buys_shield",
                ),
            ),
        },
    ),
    Primitive(
        "dagger",
        {
            "enabled": _enum((False,), (True,)),
            "source": _enum(
                (), ("armoury", "mission_choice", "traitors_gift", "tie_break_draw", "stolen_card")
            ),
            "window": _enum((), ("next_banishment", "any_of_next_n_round_tables")),
            "vote_multiplier": _enum((), (2,)),
            "usable_in_finale": _enum((), (False, True)),
            "visibility": _enum((), ("secret", "public", "traitors_chose_holder")),
            "instead_of": _enum((), ("none", "shield")),
        },
        optional=("source", "window", "vote_multiplier", "usable_in_finale", "visibility", "instead_of"),
    ),
    Primitive(
        "seer",
        {
            "enabled": _enum((True, False)),
            "source": _enum(("mission_biggest_personal_bank",), ()),
            "timing": _enum(
                ("after_banishment_before_final_round_table",),
                ("after_round_table_mid_game",),
            ),
            "uses": _enum((1,), ()),
            "reveal": _enum(("private_true_role_to_seer",), ("public_role_reveal",)),
            "seer_revealed_to_target": _enum((False,), (True,)),
            "post_reveal_murder": _enum(("none_final_sequence",), ("continues",)),
        },
        optional=("source", "timing", "uses", "reveal", "seer_revealed_to_target", "post_reveal_murder"),
    ),
    Primitive(
        "recruitment",
        {
            # ``false`` needs ``early_traitor_depletion.sole_traitor:
            # no_replacement`` (unsupported), so it cannot execute yet.
            "enabled": _enum((True,), (False,)),
            "trigger": _enum(
                ("director_triggered",),
                ("automatic_after_traitor_banished", "night_one", "two_traitors_remain", "production_trial"),
            ),
            "modes": ListParam(
                _enum(
                    (
                        "standard_offer",
                        "sole_traitor_ultimatum",
                        "early_recruit_chooses_murder",
                        "duel",
                        "accomplice_trial",
                    ),
                    (
                        "blackmail",
                        "cloak_one_of_two",
                        "midnight_plea",
                    ),
                )
            ),
            "standard_refusal": _enum(
                ("remains_faithful_no_murder",), ("remains_faithful_plus_murder",)
            ),
            "standard_replaces_murder": _enum((True,), (False,)),
            "ultimatum_refusal": _enum(("immediate_murder",), ()),
            "ultimatum_accept_night": _enum(
                ("pair_may_murder_another_immediately",), ("no_further_murder",)
            ),
            "role_transition": _enum(("on_acceptance",), ()),
            "recruit_meets_traitors": _enum(("immediately",), ("after_first_night",)),
        },
        optional=(
            "trigger",
            "modes",
            "standard_refusal",
            "standard_replaces_murder",
            "ultimatum_refusal",
            "ultimatum_accept_night",
            "role_transition",
            "recruit_meets_traitors",
        ),
    ),
    Primitive(
        "murder",
        {
            "mode": _enum(
                ("conclave", "shortlist"),
                ("plain_sight", "face_to_face", "death_match", "blocked"),
            ),
            "variants": ListParam(
                _enum(
                    (),
                    (
                        "kiss_of_death",
                        "poisoned_chalice",
                        "poisoned_apple",
                        "death_match",
                        "on_trial_shortlist",
                        "death_row",
                        "blocked_by_mission",
                        "sacrifice_chain",
                        "death_parade",
                        "cursed_object",
                        "condemnation",
                        "family_tree_cage",
                    ),
                )
            ),
            "reveal_delay": _enum(("breakfast",), ("end_of_mission", "end_of_wake", "immediate")),
            "pool": _enum(("alive_faithful", "shortlist_only"), ()),
            "traitors_know_teammates": _enum((True,), (False,)),
        },
    ),
    Primitive(
        "banishment",
        {
            "vote": _enum(("private_then_sequential_reveal",), ("public_show_of_hands",)),
            "tie_first": _enum(("runoff_tied_only",), ()),
            "tie_second": _enum(
                ("random_among_tied", "dagger_chest"),
                ("revote_tied_immune", "pleas_then_revote", "unknown"),
            ),
            "role_reveal": _enum(("revealed_until_stop_point",), ()),
            "role_reveal_stops_at": _enum(
                ROSTER_ENTRY_REVEAL_STOPS,
                (
                    "never",
                    "finale_banishments",
                    "final_day",
                    "fire_only",
                    "banishment_to_four",
                ),
            ),
            "override": _enum(("none", "pardon")),
        },
    ),
    Primitive(
        "early_traitor_depletion",
        {
            "sole_traitor": _enum(
                ("director_ultimatum_available",), ("automatic_ultimatum", "no_replacement")
            ),
            "all_traitors_gone": _enum(
                ("continue_without_murder",),
                ("faithful_win_immediately", "replacement_traitor_appointed"),
            ),
            "majority_autowin": _enum((False,), (True,)),
        },
    ),
    Primitive(
        "finale",
        {
            "entry_count": _enum((3, 4, 5), (2, "3_or_4")),
            "entry_murder": _enum((False,), (True,)),
            "mechanism": _enum(("vote_to_end",), ("no_end_vote_any_traitor_wins",)),
            "end_vote": _enum(("unanimous",), ("majority",)),
            "continue_aggregation": _enum(("any_banish_again",), ()),
            "terminal_at": _enum((2,), (1, 3)),
            "banish_vote": _enum(
                ("private_then_sequential_reveal",), ("public_pouches_only",)
            ),
            "role_reveal": _enum((False,), (True,)),
            "prize_split": _enum(
                ("traitors_split_equally_else_faithful_split_equally",),
                ("runner_up_takes", "forfeited"),
            ),
            "dilemma": _enum(("none",), ("share_steal", "verraad_trouw")),
            "terminal_policy_pack": _enum(
                ("uk_s3_vote_or_end",), ("us_s2_vote_or_end", "au_s2_three_player_dilemma")
            ),
        },
    ),
    Primitive(
        "lifecycle",
        {
            "phase_graph_policy": _enum(("uk_s3_lifecycle",), ()),
            "day_1_round_table": _enum((False,), (True,)),
        },
    ),
    Primitive(
        "missions",
        {
            "shared_prize_building": _enum((True,), (False,)),
            "role_conditioned_sabotage": _enum((False,), (True,)),
        },
    ),
    Primitive(
        "twists",
        {"enabled": ListParam(_enum(("secret_traitor",), _NOT_EXECUTABLE_TWISTS))},
    ),
)

PRIMITIVES: Mapping[str, Primitive] = MappingProxyType({p.name: p for p in _PRIMITIVE_LIST})
REQUIRED_PRIMITIVES: Tuple[str, ...] = tuple(p.name for p in _PRIMITIVE_LIST)


def validate_mechanics(
    mechanics: object, path: str = "mechanics", unsupported: Optional[list] = None
) -> None:
    """Fail closed unless every primitive section matches the registry.

    With ``unsupported`` (a list), registered-but-unexecutable values are
    appended to it instead of raising, so a caller can report every reason a
    well-formed profile is unrunnable. Unknown values and structural errors
    always raise.
    """
    if not isinstance(mechanics, Mapping):
        raise PrimitiveError(f"{path} must be an object")
    unknown = sorted(set(mechanics) - set(PRIMITIVES))
    if unknown:
        raise PrimitiveError(f"{path} has unregistered primitives: {unknown}")
    missing = [name for name in REQUIRED_PRIMITIVES if name not in mechanics]
    if missing:
        raise PrimitiveError(f"{path} is missing primitives: {missing}")
    for name in REQUIRED_PRIMITIVES:
        PRIMITIVES[name].validate(mechanics[name], f"{path}.{name}", unsupported)


def unsupported_reasons(path: str, value: object) -> list:
    """``unsupported value ...`` messages for one ``primitive.param`` value.

    Empty when the value is supported. Raises ``PrimitiveError`` for an
    unregistered parameter or a value outside the vocabulary.
    """
    primitive, _, param = path.partition(".")
    if primitive not in PRIMITIVES or param not in PRIMITIVES[primitive].params:
        raise PrimitiveError(f"unregistered parameter {path!r}")
    reasons: list = []
    PRIMITIVES[primitive].params[param].check(value, f"mechanics.{path}", reasons)
    return reasons


def registry_rows() -> Tuple[Tuple[str, str, str], ...]:
    """(primitive.param, supported, unsupported) rows in registry order."""
    rows = []
    for primitive in _PRIMITIVE_LIST:
        for name, param in primitive.params.items():
            rows.append(
                (f"{primitive.name}.{name}", param.supported_text(), param.unsupported_text())
            )
    return tuple(rows)


def registry_markdown_table() -> str:
    lines = [
        "| Parameter | Supported (engine executes) | Unsupported (vocabulary only) |",
        "| --- | --- | --- |",
    ]
    for param, supported, unsupported in registry_rows():
        lines.append(f"| `{param}` | {supported} | {unsupported} |")
    return "\n".join(lines)

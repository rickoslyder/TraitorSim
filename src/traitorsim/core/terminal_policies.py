"""Pure, deterministic, versioned terminal-policy contracts and resolvers.

No I/O, time, randomness, network, or LLM dependence. Presentation (serialized
reveal order) is metadata only and cannot change committed-choice outcomes.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Sequence


class TerminalPolicyError(ValueError):
    """Raised when a terminal policy or committed choice vector is invalid."""


class TerminalFamily(str, Enum):
    """Terminal rules family. Majority Split is reserved, not validated."""

    VOTE_OR_END = "vote_or_end"
    PRISONERS_DILEMMA = "prisoners_dilemma"
    MAJORITY_SPLIT = "majority_split"


class VoteOrEndChoice(str, Enum):
    BANISH_AGAIN = "banish_again"
    END_GAME = "end_game"


class DilemmaChoice(str, Enum):
    SHARE = "share"
    STEAL = "steal"


class RoleRevealMode(str, Enum):
    IMMEDIATE = "immediate"
    DEFERRED = "deferred"
    NONE = "none"


class VoteOrEndDecision(str, Enum):
    CONTINUE = "continue"
    END = "end"


class DilemmaOutcomeKind(str, Enum):
    """Valid dilemma terminal outcomes. ``NO_WINNER`` is not unresolved/error."""

    PAYOUT = "payout"
    SPLIT_PAYOUT = "split_payout"
    NO_WINNER = "no_winner"


class LayoutId(str, Enum):
    SEATED_FIRE_CIRCLE = "seated_fire_circle"
    OUTDOOR_FIRE_ARC = "outdoor_fire_arc"
    STANDING_PLATFORM_ARC = "standing_platform_arc"


class TerminalTieKind(str, Enum):
    """Edition-specific terminal name-vote tie behavior."""

    UK_TIED_TARGET_RUNOFF_THEN_DETERMINISTIC_DRAW = (
        "uk_tied_target_runoff_then_deterministic_draw"
    )
    US_FIXED_STATION_PLEA_REVOTE_FAIL_CLOSED = (
        "us_fixed_station_plea_revote_fail_closed"
    )


class UsTerminalTieMicrostate(str, Enum):
    """Exact US S2 terminal tie microstate sequence after a name-vote draw."""

    FIXED_STATION_PLEA = "fixed_station_plea"
    PRIVATE_NAME_REVOTE = "private_name_revote"
    SERIALIZED_NAME_REVEAL = "serialized_name_reveal"


class TerminalTieResolutionKind(str, Enum):
    RUNOFF_TIED_TARGETS = "runoff_tied_targets"
    DETERMINISTIC_DRAW = "deterministic_draw"
    ENTER_US_TIE_MICROSTATES = "enter_us_tie_microstates"
    FAIL_CLOSED_UNRESOLVED_DEADLOCK = "fail_closed_unresolved_deadlock"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise TerminalPolicyError(message)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _freeze_mapping(value: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(value))


def _normalize_actor_ids(actor_ids: Sequence[str]) -> tuple[str, ...]:
    if not isinstance(actor_ids, Sequence) or isinstance(actor_ids, (str, bytes)):
        raise TerminalPolicyError("actor_ids must be a non-string sequence")
    normalized = tuple(actor_ids)
    _require(len(normalized) > 0, "actor_ids must be non-empty")
    _require(all(isinstance(a, str) and a for a in normalized), "actor ids must be non-empty strings")
    _require(len(set(normalized)) == len(normalized), "actor_ids must be unique")
    return normalized


def _locked_choice_vector(
    *,
    actor_ids: Sequence[str],
    choices: Mapping[str, Any],
    allowed: type[Enum],
    label: str,
) -> Mapping[str, Enum]:
    """Accept only a complete, exactly keyed, committed choice vector."""
    expected = _normalize_actor_ids(actor_ids)
    if not isinstance(choices, Mapping):
        raise TerminalPolicyError(f"{label} choices must be a mapping")
    if len(choices) != len(expected):
        raise TerminalPolicyError(
            f"{label} choice vector must be exactly keyed to the actor roster"
        )
    locked: dict[str, Enum] = {}
    for actor_id in expected:
        if actor_id not in choices:
            raise TerminalPolicyError(
                f"{label} choice vector missing committed choice for {actor_id!r}"
            )
        raw = choices[actor_id]
        if isinstance(raw, allowed):
            choice = raw
        elif isinstance(raw, str):
            try:
                choice = allowed(raw)
            except ValueError as error:
                raise TerminalPolicyError(
                    f"{label} unknown choice for {actor_id!r}: {raw!r}"
                ) from error
        else:
            raise TerminalPolicyError(
                f"{label} malformed choice for {actor_id!r}: {raw!r}"
            )
        locked[actor_id] = choice
    extras = set(choices) - set(expected)
    if extras:
        raise TerminalPolicyError(
            f"{label} choice vector has unknown actor keys: {sorted(extras)}"
        )
    return MappingProxyType(locked)


@dataclass(frozen=True)
class RoleRevealPolicy:
    """Independent terminal role-reveal timing policy."""

    policy_id: str
    version: str
    mode: RoleRevealMode

    def validate(self) -> None:
        _require(bool(self.policy_id), "role reveal policy_id is required")
        _require(bool(self.version), "role reveal version is required")
        _require(isinstance(self.mode, RoleRevealMode), "role reveal mode is invalid")


@dataclass(frozen=True)
class LayoutPolicy:
    """Physical terminal layout policy, orthogonal to outcome rules."""

    policy_id: str
    version: str
    layout_id: LayoutId
    physical_capacity: int
    active_finalists: int
    settle_reflow_allowed: bool
    preserve_unused_stations: bool

    def validate(self) -> None:
        _require(bool(self.policy_id), "layout policy_id is required")
        _require(bool(self.version), "layout version is required")
        _require(isinstance(self.layout_id, LayoutId), "layout_id is invalid")
        _require(_is_int(self.physical_capacity) and self.physical_capacity > 0, "physical_capacity must be positive int")
        _require(_is_int(self.active_finalists) and self.active_finalists > 0, "active_finalists must be positive int")
        _require(
            self.active_finalists <= self.physical_capacity,
            "active_finalists cannot exceed physical_capacity",
        )
        _require(isinstance(self.settle_reflow_allowed, bool), "settle_reflow_allowed must be bool")
        _require(
            isinstance(self.preserve_unused_stations, bool),
            "preserve_unused_stations must be bool",
        )
        if self.preserve_unused_stations:
            _require(
                self.physical_capacity > self.active_finalists,
                "preserving unused stations requires spare physical capacity",
            )


@dataclass(frozen=True)
class TerminalTiePolicy:
    """Edition-specific terminal name-vote tie policy."""

    policy_id: str
    version: str
    kind: TerminalTieKind
    first_deadlock: TerminalTieResolutionKind
    second_deadlock: TerminalTieResolutionKind
    us_microstates: tuple[UsTerminalTieMicrostate, ...] = ()
    allow_random_loss: bool = False

    def validate(self) -> None:
        _require(bool(self.policy_id), "tie policy_id is required")
        _require(bool(self.version), "tie version is required")
        _require(isinstance(self.kind, TerminalTieKind), "tie kind is invalid")
        _require(
            isinstance(self.first_deadlock, TerminalTieResolutionKind),
            "first_deadlock is invalid",
        )
        _require(
            isinstance(self.second_deadlock, TerminalTieResolutionKind),
            "second_deadlock is invalid",
        )
        _require(isinstance(self.allow_random_loss, bool), "allow_random_loss must be bool")
        _require(
            self.allow_random_loss is False,
            "random loss is forbidden unless an admitted pack explicitly defines it",
        )
        if self.kind is TerminalTieKind.UK_TIED_TARGET_RUNOFF_THEN_DETERMINISTIC_DRAW:
            _require(
                self.first_deadlock is TerminalTieResolutionKind.RUNOFF_TIED_TARGETS,
                "UK first deadlock must be tied-target runoff",
            )
            _require(
                self.second_deadlock is TerminalTieResolutionKind.DETERMINISTIC_DRAW,
                "UK second deadlock must be explicit deterministic draw",
            )
            _require(self.us_microstates == (), "UK tie policy has no US microstates")
        elif self.kind is TerminalTieKind.US_FIXED_STATION_PLEA_REVOTE_FAIL_CLOSED:
            expected = (
                UsTerminalTieMicrostate.FIXED_STATION_PLEA,
                UsTerminalTieMicrostate.PRIVATE_NAME_REVOTE,
                UsTerminalTieMicrostate.SERIALIZED_NAME_REVEAL,
            )
            _require(
                self.first_deadlock
                is TerminalTieResolutionKind.ENTER_US_TIE_MICROSTATES,
                "US first deadlock must enter fixed-station plea microstates",
            )
            _require(
                self.second_deadlock
                is TerminalTieResolutionKind.FAIL_CLOSED_UNRESOLVED_DEADLOCK,
                "US unresolved repeated deadlock must fail closed",
            )
            _require(self.us_microstates == expected, "US tie microstate sequence is fixed")
        else:  # pragma: no cover - enum exhaustiveness
            raise TerminalPolicyError(f"unsupported tie kind: {self.kind!r}")


@dataclass(frozen=True)
class TerminalFamilyPolicy:
    """Independently versioned terminal family selection."""

    policy_id: str
    version: str
    family: TerminalFamily
    territory: str
    series: int
    validated: bool

    def validate(self) -> None:
        _require(bool(self.policy_id), "family policy_id is required")
        _require(bool(self.version), "family version is required")
        _require(isinstance(self.family, TerminalFamily), "terminal family is invalid")
        _require(bool(self.territory), "territory is required")
        _require(_is_int(self.series) and self.series > 0, "series must be positive int")
        _require(isinstance(self.validated, bool), "validated must be bool")
        if self.family is TerminalFamily.MAJORITY_SPLIT:
            _require(
                self.validated is False,
                "Majority Split is reserved and not a validated family",
            )


@dataclass(frozen=True)
class TerminalPolicyPack:
    """Orthogonal terminal family, tie, role-reveal, and layout policies."""

    pack_id: str
    version: str
    family: TerminalFamilyPolicy
    role_reveal: RoleRevealPolicy
    layout: LayoutPolicy
    tie: TerminalTiePolicy | None = None

    def validate(self) -> None:
        _require(bool(self.pack_id), "pack_id is required")
        _require(bool(self.version), "pack version is required")
        self.family.validate()
        if self.family.family is TerminalFamily.MAJORITY_SPLIT:
            raise TerminalPolicyError(
                "Majority Split is reserved unsupported; no admitted pack or resolver"
            )
        _require(
            self.family.validated is True,
            "only validated terminal families may be admitted",
        )
        self.role_reveal.validate()
        self.layout.validate()
        if self.family.family is TerminalFamily.VOTE_OR_END:
            _require(self.tie is not None, "vote-or-end packs require a tie policy")
            assert self.tie is not None
            self.tie.validate()
        elif self.family.family is TerminalFamily.PRISONERS_DILEMMA:
            _require(self.tie is None, "dilemma packs do not use name-vote tie policy")
            _require(
                self.family.validated is True,
                "only validated dilemma packs may be admitted",
            )
        elif self.family.family is TerminalFamily.MAJORITY_SPLIT:
            raise TerminalPolicyError(
                "Majority Split is reserved unsupported; no admitted pack or resolver"
            )
        else:  # pragma: no cover
            raise TerminalPolicyError(f"unknown terminal family: {self.family.family!r}")


@dataclass(frozen=True)
class VoteOrEndResult:
    """Result of the pure vote-or-end aggregation over a locked choice vector."""

    decision: VoteOrEndDecision
    locked_choices: Mapping[str, VoteOrEndChoice]
    reveal_order: tuple[str, ...] | None

    @property
    def continues(self) -> bool:
        return self.decision is VoteOrEndDecision.CONTINUE

    @property
    def ends(self) -> bool:
        return self.decision is VoteOrEndDecision.END


@dataclass(frozen=True)
class DilemmaPayout:
    actor_id: str
    amount: int


@dataclass(frozen=True)
class DilemmaResult:
    """AU S2 three-player dilemma adjudication over a locked choice vector."""

    kind: DilemmaOutcomeKind
    locked_choices: Mapping[str, DilemmaChoice]
    prize: int
    distributed_total: int
    remainder: int
    payouts: tuple[DilemmaPayout, ...]
    reveal_order: tuple[str, ...] | None

    @property
    def is_no_winner(self) -> bool:
        return self.kind is DilemmaOutcomeKind.NO_WINNER


@dataclass(frozen=True)
class TerminalTieStepResult:
    """Pure transition for a terminal name-vote deadlock under a tie policy."""

    resolution: TerminalTieResolutionKind
    microstates: tuple[UsTerminalTieMicrostate, ...]
    allow_random_loss: bool


def resolve_vote_or_end(
    *,
    actor_ids: Sequence[str],
    choices: Mapping[str, Any],
    reveal_order: Sequence[str] | None = None,
) -> VoteOrEndResult:
    """UK/US vote-or-end aggregation: any BANISH_AGAIN continues; all END_GAME ends.

    ``reveal_order`` is presentation metadata only and cannot alter the outcome.
    """
    locked = _locked_choice_vector(
        actor_ids=actor_ids,
        choices=choices,
        allowed=VoteOrEndChoice,
        label="vote-or-end",
    )
    ordered_reveal = _validate_reveal_order(actor_ids=tuple(locked), reveal_order=reveal_order)
    if any(choice is VoteOrEndChoice.BANISH_AGAIN for choice in locked.values()):
        decision = VoteOrEndDecision.CONTINUE
    else:
        # Locked vector is non-empty and only END_GAME remains.
        decision = VoteOrEndDecision.END
    return VoteOrEndResult(
        decision=decision,
        locked_choices=locked,  # type: ignore[arg-type]
        reveal_order=ordered_reveal,
    )


def resolve_au_s2_three_player_dilemma(
    *,
    actor_ids: Sequence[str],
    choices: Mapping[str, Any],
    prize: int,
    reveal_order: Sequence[str] | None = None,
) -> DilemmaResult:
    """Exact AU S2 three-player SHARE/STEAL matrix over a committed choice vector.

    Remainder is preserved explicitly; currency units are never fabricated.
    ``no_winner`` is a valid terminal outcome, not unresolved/error.
    """
    expected = _normalize_actor_ids(actor_ids)
    _require(len(expected) == 3, "AU S2 dilemma requires exactly three active finalists")
    _require(_is_int(prize) and prize >= 0, "prize must be a non-negative integer")
    locked_raw = _locked_choice_vector(
        actor_ids=expected,
        choices=choices,
        allowed=DilemmaChoice,
        label="au-s2-dilemma",
    )
    locked: Mapping[str, DilemmaChoice] = locked_raw  # type: ignore[assignment]
    ordered_reveal = _validate_reveal_order(actor_ids=expected, reveal_order=reveal_order)

    stealers = tuple(a for a, c in locked.items() if c is DilemmaChoice.STEAL)
    sharers = tuple(a for a, c in locked.items() if c is DilemmaChoice.SHARE)
    steal_count = len(stealers)

    if steal_count == 0:
        share, remainder = divmod(prize, 3)
        payouts = tuple(DilemmaPayout(actor_id=a, amount=share) for a in expected)
        return DilemmaResult(
            kind=DilemmaOutcomeKind.SPLIT_PAYOUT,
            locked_choices=locked,
            prize=prize,
            distributed_total=share * 3,
            remainder=remainder,
            payouts=payouts,
            reveal_order=ordered_reveal,
        )
    if steal_count == 1:
        sole = stealers[0]
        payouts = tuple(
            DilemmaPayout(actor_id=a, amount=(prize if a == sole else 0)) for a in expected
        )
        return DilemmaResult(
            kind=DilemmaOutcomeKind.PAYOUT,
            locked_choices=locked,
            prize=prize,
            distributed_total=prize,
            remainder=0,
            payouts=payouts,
            reveal_order=ordered_reveal,
        )
    if steal_count == 2:
        share, remainder = divmod(prize, 2)
        payout_map = {a: 0 for a in expected}
        for stealer in stealers:
            payout_map[stealer] = share
        for sharer in sharers:
            payout_map[sharer] = 0
        payouts = tuple(DilemmaPayout(actor_id=a, amount=payout_map[a]) for a in expected)
        return DilemmaResult(
            kind=DilemmaOutcomeKind.SPLIT_PAYOUT,
            locked_choices=locked,
            prize=prize,
            distributed_total=share * 2,
            remainder=remainder,
            payouts=payouts,
            reveal_order=ordered_reveal,
        )
    # steal_count == 3
    payouts = tuple(DilemmaPayout(actor_id=a, amount=0) for a in expected)
    return DilemmaResult(
        kind=DilemmaOutcomeKind.NO_WINNER,
        locked_choices=locked,
        prize=prize,
        distributed_total=0,
        remainder=prize,
        payouts=payouts,
        reveal_order=ordered_reveal,
    )


def resolve_terminal_tie_deadlock(
    *,
    policy: TerminalTiePolicy,
    deadlock_index: int,
) -> TerminalTieStepResult:
    """Resolve the pure transition for the Nth terminal name-vote deadlock (1-based)."""
    policy.validate()
    _require(_is_int(deadlock_index) and deadlock_index >= 1, "deadlock_index must be >= 1")
    if deadlock_index == 1:
        resolution = policy.first_deadlock
    elif deadlock_index == 2:
        resolution = policy.second_deadlock
    else:
        # Repeated unresolved deadlock beyond the pack's defined steps fails closed
        # for packs that forbid random loss (all admitted packs).
        if policy.kind is TerminalTieKind.US_FIXED_STATION_PLEA_REVOTE_FAIL_CLOSED:
            resolution = TerminalTieResolutionKind.FAIL_CLOSED_UNRESOLVED_DEADLOCK
        elif policy.kind is TerminalTieKind.UK_TIED_TARGET_RUNOFF_THEN_DETERMINISTIC_DRAW:
            # UK pack defines deterministic draw at second deadlock; further
            # deadlocks are not inventing random loss — still fail closed here
            # at the pure-policy layer (engine draw consumption is separate).
            resolution = TerminalTieResolutionKind.FAIL_CLOSED_UNRESOLVED_DEADLOCK
        else:  # pragma: no cover
            raise TerminalPolicyError("unsupported tie policy kind")
    microstates = (
        policy.us_microstates
        if resolution is TerminalTieResolutionKind.ENTER_US_TIE_MICROSTATES
        else ()
    )
    return TerminalTieStepResult(
        resolution=resolution,
        microstates=microstates,
        allow_random_loss=False,
    )


def _validate_reveal_order(
    *,
    actor_ids: Sequence[str],
    reveal_order: Sequence[str] | None,
) -> tuple[str, ...] | None:
    if reveal_order is None:
        return None
    if not isinstance(reveal_order, Sequence) or isinstance(reveal_order, (str, bytes)):
        raise TerminalPolicyError("reveal_order must be a non-string sequence or None")
    order = tuple(reveal_order)
    expected = set(actor_ids)
    _require(len(order) == len(actor_ids), "reveal_order must list each actor exactly once")
    _require(len(set(order)) == len(order), "reveal_order must not contain duplicates")
    _require(set(order) == expected, "reveal_order must match the locked actor roster")
    return order


def majority_split_resolver_available() -> bool:
    """Majority Split is reserved only; behavior is not validated."""
    return False


def admit_terminal_policy_pack(pack: TerminalPolicyPack) -> TerminalPolicyPack:
    """Validate and return an admitted terminal policy pack (fail closed)."""
    pack.validate()
    return pack


# ---------------------------------------------------------------------------
# Admitted packs (versioned validated data)
# ---------------------------------------------------------------------------

UK_S3_VOTE_OR_END = admit_terminal_policy_pack(
    TerminalPolicyPack(
        pack_id="uk_s3_vote_or_end",
        version="1.0.0",
        family=TerminalFamilyPolicy(
            policy_id="uk_s3_family_vote_or_end",
            version="1.0.0",
            family=TerminalFamily.VOTE_OR_END,
            territory="UK",
            series=3,
            validated=True,
        ),
        role_reveal=RoleRevealPolicy(
            policy_id="uk_s3_terminal_role_reveal_none",
            version="1.0.0",
            mode=RoleRevealMode.NONE,
        ),
        layout=LayoutPolicy(
            policy_id="uk_s3_terminal_layout_seated_fire_circle",
            version="1.0.0",
            layout_id=LayoutId.SEATED_FIRE_CIRCLE,
            physical_capacity=4,
            active_finalists=4,
            settle_reflow_allowed=True,
            preserve_unused_stations=False,
        ),
        tie=TerminalTiePolicy(
            policy_id="uk_s3_terminal_tie_runoff_then_deterministic_draw",
            version="1.0.0",
            kind=TerminalTieKind.UK_TIED_TARGET_RUNOFF_THEN_DETERMINISTIC_DRAW,
            first_deadlock=TerminalTieResolutionKind.RUNOFF_TIED_TARGETS,
            second_deadlock=TerminalTieResolutionKind.DETERMINISTIC_DRAW,
            us_microstates=(),
            allow_random_loss=False,
        ),
    )
)

US_S2_VOTE_OR_END = admit_terminal_policy_pack(
    TerminalPolicyPack(
        pack_id="us_s2_vote_or_end",
        version="1.0.0",
        family=TerminalFamilyPolicy(
            policy_id="us_s2_family_vote_or_end",
            version="1.0.0",
            family=TerminalFamily.VOTE_OR_END,
            territory="US",
            series=2,
            validated=True,
        ),
        # Role reveal is a separate policy field, not inferred from edition.
        # Sampled US S2 terminal banishments use immediate reveal; kept explicit.
        role_reveal=RoleRevealPolicy(
            policy_id="us_s2_terminal_role_reveal_immediate",
            version="1.0.0",
            mode=RoleRevealMode.IMMEDIATE,
        ),
        layout=LayoutPolicy(
            policy_id="us_s2_terminal_layout_standing_platform_arc",
            version="1.0.0",
            layout_id=LayoutId.STANDING_PLATFORM_ARC,
            physical_capacity=4,
            active_finalists=4,
            settle_reflow_allowed=True,
            preserve_unused_stations=False,
        ),
        tie=TerminalTiePolicy(
            policy_id="us_s2_terminal_tie_plea_revote_fail_closed",
            version="1.0.0",
            kind=TerminalTieKind.US_FIXED_STATION_PLEA_REVOTE_FAIL_CLOSED,
            first_deadlock=TerminalTieResolutionKind.ENTER_US_TIE_MICROSTATES,
            second_deadlock=TerminalTieResolutionKind.FAIL_CLOSED_UNRESOLVED_DEADLOCK,
            us_microstates=(
                UsTerminalTieMicrostate.FIXED_STATION_PLEA,
                UsTerminalTieMicrostate.PRIVATE_NAME_REVOTE,
                UsTerminalTieMicrostate.SERIALIZED_NAME_REVEAL,
            ),
            allow_random_loss=False,
        ),
    )
)

AU_S2_THREE_PLAYER_DILEMMA = admit_terminal_policy_pack(
    TerminalPolicyPack(
        pack_id="au_s2_three_player_dilemma",
        version="1.0.0",
        family=TerminalFamilyPolicy(
            policy_id="au_s2_family_prisoners_dilemma",
            version="1.0.0",
            family=TerminalFamily.PRISONERS_DILEMMA,
            territory="AU",
            series=2,
            validated=True,
        ),
        role_reveal=RoleRevealPolicy(
            policy_id="au_s2_terminal_role_reveal_none",
            version="1.0.0",
            mode=RoleRevealMode.NONE,
        ),
        layout=LayoutPolicy(
            policy_id="au_s2_terminal_layout_outdoor_fire_arc",
            version="1.0.0",
            layout_id=LayoutId.OUTDOOR_FIRE_ARC,
            physical_capacity=4,
            active_finalists=3,
            settle_reflow_allowed=False,
            preserve_unused_stations=True,
        ),
        tie=None,
    )
)

ADMITTED_TERMINAL_POLICY_PACKS: Mapping[str, TerminalPolicyPack] = _freeze_mapping(
    {
        UK_S3_VOTE_OR_END.pack_id: UK_S3_VOTE_OR_END,
        US_S2_VOTE_OR_END.pack_id: US_S2_VOTE_OR_END,
        AU_S2_THREE_PLAYER_DILEMMA.pack_id: AU_S2_THREE_PLAYER_DILEMMA,
    }
)


def get_admitted_terminal_policy_pack(pack_id: str) -> TerminalPolicyPack:
    try:
        return ADMITTED_TERMINAL_POLICY_PACKS[pack_id]
    except KeyError as error:
        raise TerminalPolicyError(f"Unknown terminal policy pack: {pack_id!r}") from error

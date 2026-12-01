"""Core game state data structures.

Voice Integration:
    GameState can optionally emit voice events when significant game events
    occur (murders, banishments, phase transitions). Set voice_emitter
    to enable automatic voice generation for events.

    Example:
        from traitorsim.voice import create_voice_emitter, VoiceMode

        voice_emitter = create_voice_emitter(mode=VoiceMode.EPISODE)
        game_state.voice_emitter = voice_emitter
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Dict, Optional, Any, Callable, Coroutine, TYPE_CHECKING
import numpy as np
from .enums import GamePhase, Role

if TYPE_CHECKING:
    from ..voice.voice_emitter import VoiceEmitter


class ShieldVisibility(str, Enum):
    """Identity visibility attached to one Shield grant."""

    PUBLIC = "public"
    PRIVATE = "private"


class ShieldGrantStatus(str, Enum):
    """Authoritative lifecycle state for one Shield grant."""

    PENDING = "pending"
    CONSUMED = "consumed"
    EXPIRED = "expired"


class RecruitmentMode(str, Enum):
    """Closed set of director-selectable recruitment night paths."""

    STANDARD = "standard"
    SOLE_TRAITOR_ULTIMATUM = "sole_traitor_ultimatum"
    # Ireland S2: night-one recruit who alone picks the murder from the
    # original Traitors' shortlist (recruit plus murder, not instead of it).
    EARLY_RECRUIT_CHOOSES_MURDER = "early_recruit_chooses_murder"
    # UK Celebrity S2: night-one duel. Two Faithfuls plead; the Traitors
    # recruit one and murder the other (recruit plus murder of the reject).
    DUEL = "duel"
    # US New Blood: two Accomplices; the original Traitors cloak one and
    # murder the other (recruit plus murder, any director-scheduled night).
    ACCOMPLICE_TRIAL = "accomplice_trial"


# Modes that name two candidates: one is offered recruitment, one is murdered.
PAIR_RECRUITMENT_MODES = frozenset({RecruitmentMode.DUEL, RecruitmentMode.ACCOMPLICE_TRIAL})


class RecruitmentStatus(str, Enum):
    """Host-ground-truth lifecycle for a recruitment directive."""

    PENDING = "pending"
    RESOLVED = "resolved"
    REJECTED = "rejected"


class SeerDirectiveStatus(str, Enum):
    """Authoritative lifecycle of the director-triggered Seer mission."""

    SCHEDULED = "scheduled"
    CANDIDATE_SELECTED = "candidate_selected"
    RESOLVED = "resolved"
    NO_VEST = "no_vest"
    REJECTED = "rejected"


class FinaleStatus(str, Enum):
    """Closed lifecycle for the authoritative final-firepit resolver."""

    NOT_STARTED = "not_started"
    ACTIVE = "active"
    ENDED = "ended"
    UNRESOLVED = "unresolved"


class FinaleActionKind(str, Enum):
    """Closed kinds for one host-authorized finale interaction."""

    DECISION = "decision"
    BANISHMENT = "banishment"


class FinaleActionSubround(str, Enum):
    """Closed subrounds for one host-authorized finale interaction."""

    DECISION = "decision"
    INITIAL = "initial"
    RUNOFF = "runoff"


@dataclass(frozen=True)
class FinaleActionAuthority:
    """Strict host-only capability for exactly one finale agent request."""

    action_id: str
    kind: FinaleActionKind
    day: int
    finale_round: int
    subround: FinaleActionSubround
    eligible_voter_id: str
    allowed_options: tuple[str, ...] = ()
    allowed_target_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            not isinstance(self.action_id, str)
            or not self.action_id
            or type(self.day) is not int
            or self.day < 1
            or type(self.finale_round) is not int
            or self.finale_round < 1
            or not isinstance(self.kind, FinaleActionKind)
            or not isinstance(self.subround, FinaleActionSubround)
            or not isinstance(self.eligible_voter_id, str)
            or not self.eligible_voter_id
            or type(self.allowed_options) is not tuple
            or type(self.allowed_target_ids) is not tuple
            or not all(
                isinstance(value, str) and value for value in self.allowed_options
            )
            or not all(
                isinstance(value, str) and value for value in self.allowed_target_ids
            )
        ):
            raise ValueError("Malformed finale action authority")
        if self.kind is FinaleActionKind.DECISION:
            valid_shape = (
                self.subround is FinaleActionSubround.DECISION
                and self.allowed_options == ("end", "banish")
                and not self.allowed_target_ids
            )
        else:
            valid_shape = (
                self.subround
                in {FinaleActionSubround.INITIAL, FinaleActionSubround.RUNOFF}
                and not self.allowed_options
                and bool(self.allowed_target_ids)
            )
        if not valid_shape:
            raise ValueError("Finale action kind and ballot shape do not match")

    @staticmethod
    def stable_id(
        day: int,
        finale_round: int,
        kind: FinaleActionKind,
        subround: FinaleActionSubround,
        voter_id: str,
    ) -> str:
        """Return the deterministic identity of one sequential finale request."""
        return (
            f"finale-action-day-{day}-round-{finale_round}-"
            f"{kind.value}-{subround.value}-voter-{voter_id}"
        )

    def to_context_dict(self) -> Dict[str, Any]:
        """Create the exact advisory copy injected into one agent context."""
        return {
            "action_id": self.action_id,
            "kind": self.kind.value,
            "day": self.day,
            "finale_round": self.finale_round,
            "subround": self.subround.value,
            "eligible_voter_id": self.eligible_voter_id,
            "allowed_options": list(self.allowed_options),
            "allowed_target_ids": list(self.allowed_target_ids),
        }


@dataclass
class FinaleState:
    """JSON-safe UK S3 finale authority; public records remain role-free."""

    status: FinaleStatus = FinaleStatus.NOT_STARTED
    entry_day: Optional[int] = None
    initial_roster_ids: List[str] = field(default_factory=list)
    round_number: int = 0
    decision_rounds: List[Dict[str, Any]] = field(default_factory=list)
    banishment_rounds: List[Dict[str, Any]] = field(default_factory=list)
    banished_player_ids: List[str] = field(default_factory=list)
    banished_true_roles: Dict[str, str] = field(default_factory=dict)
    terminal_condition: Optional[str] = None
    winner: Optional[Role] = None
    unresolved_reason: Optional[str] = None
    # Durable resume flags (not ephemeral capabilities).
    started_emitted: bool = False
    b6a_consumed: bool = False
    ended_emitted: bool = False
    banished_emitted_ids: List[str] = field(default_factory=list)
    # Deliberately omitted from to_dict(): this is an ephemeral host capability.
    active_action_authority: Optional[FinaleActionAuthority] = field(
        default=None, repr=False, compare=False
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status.value,
            "entry_day": self.entry_day,
            "initial_roster_ids": list(self.initial_roster_ids),
            "round_number": self.round_number,
            "decision_rounds": [dict(item) for item in self.decision_rounds],
            "banishment_rounds": [dict(item) for item in self.banishment_rounds],
            "banished_player_ids": list(self.banished_player_ids),
            "banished_true_roles": dict(self.banished_true_roles),
            "terminal_condition": self.terminal_condition,
            "winner": self.winner.value if self.winner is not None else None,
            "unresolved_reason": self.unresolved_reason,
            "started_emitted": bool(self.started_emitted),
            "b6a_consumed": bool(self.b6a_consumed),
            "ended_emitted": bool(self.ended_emitted),
            "banished_emitted_ids": list(self.banished_emitted_ids),
        }

    @classmethod
    def from_dict(cls, data: object) -> "FinaleState":
        """Strict restore of durable finale authority (no ephemeral capabilities)."""
        if not isinstance(data, dict):
            raise ValueError("finale payload must be an object")
        for field_name in ("started_emitted", "b6a_consumed", "ended_emitted"):
            value = data.get(field_name, False)
            if type(value) is not bool:
                raise ValueError(f"finale {field_name} must be a boolean")
        emitted_ids = data.get("banished_emitted_ids", [])
        if not isinstance(emitted_ids, list) or not all(
            isinstance(item, str) and item for item in emitted_ids
        ):
            raise ValueError("finale banished_emitted_ids must be a string array")
        if len(emitted_ids) != len(set(emitted_ids)):
            raise ValueError("finale banished_emitted_ids must be unique")
        status_raw = data.get("status", FinaleStatus.NOT_STARTED.value)
        try:
            status = FinaleStatus(status_raw)
        except ValueError as exc:
            raise ValueError(f"invalid finale status: {status_raw!r}") from exc
        winner_raw = data.get("winner")
        winner: Optional[Role] = None
        if winner_raw is not None:
            if not isinstance(winner_raw, str):
                raise ValueError("finale winner must be a role string or null")
            try:
                winner = Role(winner_raw.lower())
            except ValueError as exc:
                raise ValueError(f"invalid finale winner: {winner_raw!r}") from exc
        entry_day = data.get("entry_day")
        if entry_day is not None and (type(entry_day) is not int or entry_day < 1):
            raise ValueError("finale entry_day must be a positive integer or null")
        round_number = data.get("round_number", 0)
        if type(round_number) is not int or round_number < 0:
            raise ValueError("finale round_number must be a non-negative integer")
        initial = data.get("initial_roster_ids") or []
        decisions = data.get("decision_rounds") or []
        ballots = data.get("banishment_rounds") or []
        banished = data.get("banished_player_ids") or []
        roles = data.get("banished_true_roles") or {}
        if not isinstance(initial, list) or not all(
            isinstance(x, str) and x for x in initial
        ):
            raise ValueError("finale initial_roster_ids must be a string array")
        if not isinstance(decisions, list) or not all(
            isinstance(x, dict) for x in decisions
        ):
            raise ValueError("finale decision_rounds must be an object array")
        if not isinstance(ballots, list) or not all(isinstance(x, dict) for x in ballots):
            raise ValueError("finale banishment_rounds must be an object array")
        for record in [*decisions, *ballots]:
            marker = record.get("publication_complete", False)
            if type(marker) is not bool:
                raise ValueError("finale round publication_complete must be a boolean")
        if not isinstance(banished, list) or not all(
            isinstance(x, str) and x for x in banished
        ):
            raise ValueError("finale banished_player_ids must be a string array")
        allowed_roles = {role.value for role in Role}
        if not isinstance(roles, dict) or not all(
            isinstance(k, str)
            and isinstance(v, str)
            and v in allowed_roles
            for k, v in roles.items()
        ):
            raise ValueError(
                "finale banished_true_roles must map IDs to valid role values"
            )

        terminal_condition = data.get("terminal_condition")
        unresolved_reason = data.get("unresolved_reason")
        for field_name, value in (
            ("terminal_condition", terminal_condition),
            ("unresolved_reason", unresolved_reason),
        ):
            if value is not None and (not isinstance(value, str) or not value):
                raise ValueError(f"finale {field_name} must be a non-empty string or null")
        if len(initial) != len(set(initial)) or len(banished) != len(set(banished)):
            raise ValueError("finale player ID arrays must be unique")
        if not set(emitted_ids).issubset(set(banished)):
            raise ValueError("finale banished_emitted_ids must reference banished players")

        started_emitted = data.get("started_emitted", False)
        b6a_consumed = data.get("b6a_consumed", False)
        ended_emitted = data.get("ended_emitted", False)
        has_round_authority = bool(
            initial
            or decisions
            or ballots
            or banished
            or roles
            or emitted_ids
            or round_number
        )
        invalid_combination = False
        if status is FinaleStatus.NOT_STARTED:
            invalid_combination = bool(
                entry_day is not None
                or has_round_authority
                or terminal_condition is not None
                or winner is not None
                or unresolved_reason is not None
                or started_emitted
                or b6a_consumed
                or ended_emitted
            )
        elif status is FinaleStatus.ACTIVE:
            invalid_combination = bool(
                entry_day is None
                or not initial
                or not b6a_consumed
                or terminal_condition is not None
                or winner is not None
                or unresolved_reason is not None
                or ended_emitted
            )
        elif status is FinaleStatus.ENDED:
            invalid_combination = bool(
                entry_day is None
                or not initial
                or not started_emitted
                or not b6a_consumed
                or terminal_condition
                not in {"unanimous_end", "minimum_roster_reached"}
                or winner is None
                or unresolved_reason is not None
            )
        elif status is FinaleStatus.UNRESOLVED:
            invalid_combination = bool(
                terminal_condition is not None
                or winner is not None
                or unresolved_reason is None
                or ended_emitted
            )
        if invalid_combination:
            raise ValueError("finale authority combination is inconsistent")

        return cls(
            status=status,
            entry_day=entry_day,
            initial_roster_ids=list(initial),
            round_number=round_number,
            decision_rounds=[dict(item) for item in decisions],
            banishment_rounds=[dict(item) for item in ballots],
            banished_player_ids=list(banished),
            banished_true_roles=dict(roles),
            terminal_condition=terminal_condition,
            winner=winner,
            unresolved_reason=unresolved_reason,
            started_emitted=data.get("started_emitted", False),
            b6a_consumed=data.get("b6a_consumed", False),
            ended_emitted=data.get("ended_emitted", False),
            banished_emitted_ids=list(emitted_ids),
        )


@dataclass
class SeerDirective:
    """Host-only authority for candidate selection, vesting, and one reveal."""

    directive_id: str
    day: int
    status: SeerDirectiveStatus = SeerDirectiveStatus.SCHEDULED
    candidate_id: Optional[str] = None
    tied_highest_ids: List[str] = field(default_factory=list)
    tie_policy: Optional[str] = None
    selected_target_id: Optional[str] = None
    private_reveal_result: Optional[str] = None
    resolution_reason: Optional[str] = None
    selection_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "directive_id": self.directive_id,
            "day": self.day,
            "status": self.status.value,
            "candidate_id": self.candidate_id,
            "tied_highest_ids": list(self.tied_highest_ids),
            "tie_policy": self.tie_policy,
            "selected_target_id": self.selected_target_id,
            "private_reveal_result": self.private_reveal_result,
            "resolution_reason": self.resolution_reason,
            "selection_reason": self.selection_reason,
        }


@dataclass(frozen=True)
class SeerHistoryRecord:
    """Immutable host-only snapshot of one completed directive."""

    directive_id: str
    day: int
    status: SeerDirectiveStatus
    candidate_id: Optional[str]
    tied_highest_ids: List[str]
    tie_policy: Optional[str]
    selected_target_id: Optional[str]
    private_reveal_result: Optional[str]
    resolution_reason: Optional[str]
    selection_reason: Optional[str]

    @classmethod
    def from_directive(cls, directive: SeerDirective) -> "SeerHistoryRecord":
        return cls(
            directive_id=directive.directive_id,
            day=directive.day,
            status=directive.status,
            candidate_id=directive.candidate_id,
            tied_highest_ids=list(directive.tied_highest_ids),
            tie_policy=directive.tie_policy,
            selected_target_id=directive.selected_target_id,
            private_reveal_result=directive.private_reveal_result,
            resolution_reason=directive.resolution_reason,
            selection_reason=directive.selection_reason,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "directive_id": self.directive_id,
            "day": self.day,
            "status": self.status.value,
            "candidate_id": self.candidate_id,
            "tied_highest_ids": list(self.tied_highest_ids),
            "tie_policy": self.tie_policy,
            "selected_target_id": self.selected_target_id,
            "private_reveal_result": self.private_reveal_result,
            "resolution_reason": self.resolution_reason,
            "selection_reason": self.selection_reason,
        }


@dataclass
class NoMurderFinalTransition:
    """Typed B6a boundary consumed by the B6b final-firepit loop."""

    active: bool = False
    entry_day: Optional[int] = None
    surviving_roster_ids: List[str] = field(default_factory=list)
    observed_roster_ids: List[str] = field(default_factory=list)
    target_roster: int = 4
    target_match: Optional[bool] = None
    transition_reason: Optional[str] = None
    winner: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "active": self.active,
            "entry_day": self.entry_day,
            "surviving_roster_ids": list(self.surviving_roster_ids),
            "observed_roster_ids": list(self.observed_roster_ids),
            "target_roster": self.target_roster,
            "target_match": self.target_match,
            "transition_reason": self.transition_reason,
            "winner": self.winner,
        }


def recruitment_directive_id(
    night: int, mode: RecruitmentMode, target_player_id: str, second: Optional[str] = None
) -> str:
    """Deterministic directive ID; a pair mode lists both (sorted) candidates."""
    suffix = target_player_id if second is None else f"{target_player_id}-{second}"
    return f"recruitment-night-{night:03d}-{mode.value}-{suffix}"


@dataclass
class RecruitmentDirective:
    """Typed host directive. It is never part of contestant projections."""

    directive_id: str
    night: int
    mode: RecruitmentMode
    target_player_id: str
    status: RecruitmentStatus = RecruitmentStatus.PENDING
    resolution: Optional[Dict[str, Any]] = None
    # Pair modes only (duel, accomplice trial): the second candidate
    # (``target_player_id`` is the first; the pair is stored sorted).
    second_target_player_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Return a deterministic JSON-safe host representation."""
        data = {
            "directive_id": self.directive_id,
            "night": self.night,
            "mode": self.mode.value,
            "target_player_id": self.target_player_id,
            "status": self.status.value,
            "resolution": self.resolution,
        }
        if self.second_target_player_id is not None:
            data["second_target_player_id"] = self.second_target_player_id
        return data

    @property
    def pleader_ids(self) -> List[str]:
        """Pair-mode candidates (empty for single-target modes)."""
        if self.second_target_player_id is None:
            return []
        return [self.target_player_id, self.second_target_player_id]


@dataclass(frozen=True)
class ShieldGrantRequest:
    """Mission-to-engine request to award one Shield for a murder cycle."""

    holder_id: str
    designated_murder_day: int
    visibility: ShieldVisibility


@dataclass
class ShieldGrant:
    """Host-ground-truth record of one awarded Shield."""

    grant_id: str
    holder_id: str
    awarded_day: int
    designated_murder_day: int
    visibility: ShieldVisibility
    status: ShieldGrantStatus = ShieldGrantStatus.PENDING
    resolution_day: Optional[int] = None
    resolution_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Return a stable JSON-safe host representation."""
        return {
            "grant_id": self.grant_id,
            "holder_id": self.holder_id,
            "awarded_day": self.awarded_day,
            "designated_murder_day": self.designated_murder_day,
            "visibility": self.visibility.value,
            "status": self.status.value,
            "resolution_day": self.resolution_day,
            "resolution_reason": self.resolution_reason,
        }


@dataclass
class Player:
    """Represents a player in the game."""

    id: str  # e.g., "player_01"
    name: str  # e.g., "Diane"
    role: Role
    alive: bool = True
    has_shield: bool = False
    has_dagger: bool = False
    has_seer: bool = False  # Seer power allows checking one player's true role
    was_recruited: bool = False  # True if converted from Faithful to Traitor
    is_human: bool = False  # True if controlled by a human player

    # Big Five personality traits (0.0 to 1.0)
    personality: Dict[str, float] = field(default_factory=dict)
    # {"openness": 0.75, "conscientiousness": 0.60, ...}

    # Stats for missions
    stats: Dict[str, float] = field(default_factory=dict)
    # {"intellect": 0.8, "dexterity": 0.4, "social_influence": 0.9}

    # Agent metadata
    memory_path: Optional[str] = None  # Path to agent's memory directory

    # Archetype and persona data (from World Bible system)
    archetype_id: Optional[str] = None  # e.g., "prodigy", "charming_sociopath"
    archetype_name: Optional[str] = None  # e.g., "The Prodigy"
    demographics: Dict[str, any] = field(default_factory=dict)
    # {"age": 29, "location": "Manchester", "occupation": "NHS nurse", "ethnicity": "British-Pakistani"}
    backstory: Optional[str] = None  # Rich narrative from Deep Research
    strategic_profile: Optional[str] = None  # How they approach the game

    def __post_init__(self):
        """Initialize default personality and stats if not provided."""
        if not self.personality:
            # Default balanced personality
            self.personality = {
                "openness": 0.5,
                "conscientiousness": 0.5,
                "extraversion": 0.5,
                "agreeableness": 0.5,
                "neuroticism": 0.5,
            }
        if not self.stats:
            self.stats = {
                "intellect": 0.5,
                "dexterity": 0.5,
                "social_influence": 0.5,
            }


@dataclass
class TrustMatrix:
    """
    Matrix tracking suspicion scores between players.
    M[i][j] = Player i's suspicion of Player j
    0.0 = Absolute trust
    1.0 = Absolute certainty of treachery
    """

    player_ids: List[str]
    matrix: np.ndarray = field(init=False)

    def __post_init__(self):
        n = len(self.player_ids)
        # Initialize with neutral suspicion (0.5)
        self.matrix = np.full((n, n), 0.5)
        # Diagonal is 0 (no self-suspicion)
        np.fill_diagonal(self.matrix, 0.0)

    def get_suspicion(self, observer_id: str, suspect_id: str) -> float:
        """Get observer's suspicion of suspect."""
        i = self.player_ids.index(observer_id)
        j = self.player_ids.index(suspect_id)
        return float(self.matrix[i, j])

    def update_suspicion(
        self, observer_id: str, suspect_id: str, delta: float, clamp: bool = True
    ):
        """Update suspicion score by delta."""
        i = self.player_ids.index(observer_id)
        j = self.player_ids.index(suspect_id)
        self.matrix[i, j] += delta
        if clamp:
            self.matrix[i, j] = np.clip(self.matrix[i, j], 0.0, 1.0)

    def get_all_suspicions(self, observer_id: str) -> Dict[str, float]:
        """Get all suspicion scores for an observer."""
        i = self.player_ids.index(observer_id)
        return {
            player_id: float(self.matrix[i, j])
            for j, player_id in enumerate(self.player_ids)
            if player_id != observer_id
        }


@dataclass
class GameState:
    """Complete game state."""

    day: int = 1
    phase: GamePhase = GamePhase.INIT
    prize_pot: float = 0.0
    # Authoritative lifecycle cursor (JSON-safe dict). Not a full GameState
    # snapshot — only the phase-graph resumption boundary.
    phase_cursor: Optional[Dict[str, Any]] = None
    # Persisted GAME_END / terminal publication microstate (not engine-private).
    lifecycle_result: Optional[str] = None
    game_end_announcement_completed: bool = False
    game_ended_published: bool = False
    # Finale payout record (beneficiary, recipients, equal share), set at
    # GAME_END. ``beneficiary: charity`` means the pot goes to charity.
    prize_award: Optional[Dict[str, Any]] = None
    # Pot adjustments outside missions (New Blood ``traitor_banish_bonus``).
    # Public facts: each follows a revealed Traitor banishment.
    prize_adjustment_history: List[Dict[str, Any]] = field(default_factory=list)
    # New Blood pardon (``banishment.override: pardon``): host record of the
    # one mission-won pardon (holder, day, status, pardoned player).
    pardon_record: Optional[Dict[str, Any]] = None
    # IE S2 night-one recruit (``early_recruit_chooses_murder``): host-only.
    # A recruit listed here is a Traitor but does not meet the other Traitors
    # until her recruitment night's murder is resolved.
    unmet_recruit_ids: List[str] = field(default_factory=list)

    players: List[Player] = field(default_factory=list)
    trust_matrix: Optional[TrustMatrix] = None

    # History tracking
    murdered_players: List[str] = field(default_factory=list)
    banished_players: List[str] = field(default_factory=list)
    vote_history: List[Dict] = field(default_factory=list)
    # Legacy compatibility view: one final effective voter -> target mapping per
    # Round Table.  The complete authoritative ordinary/runoff evidence is below.
    ballot_round_history: List[Dict[str, Any]] = field(default_factory=list)
    # Public, role-free Round Table records.
    roundtable_statement_history: List[Dict[str, Any]] = field(default_factory=list)
    vote_explanation_history: List[Dict[str, Any]] = field(default_factory=list)
    # Public, role-safe day record for speaker summaries: breakfast murder
    # reveals, Round Table banishments (role only when publicly revealed) and
    # pardons. Each entry: {day, kind, player_id, player_name[, revealed_role]}.
    public_day_record: List[Dict[str, Any]] = field(default_factory=list)
    # Seed for engine-owned deliberation structure (speaking order).
    game_seed: Optional[int] = None
    recruited_players: List[str] = field(
        default_factory=list
    )  # Players who were recruited
    # Director directives and complete outcomes are host-only authority.
    recruitment_directives: List[RecruitmentDirective] = field(default_factory=list)
    recruitment_history: List[Dict[str, Any]] = field(default_factory=list)
    # Host-only: the day of the latest ordinary Round Table that banished a
    # true Traitor (the director recruitment policy's trigger), and one record
    # per policy evaluation (scheduled or skipped, with Traitor nominations).
    last_traitor_banishment_day: Optional[int] = None
    director_recruitment_policy_history: List[Dict[str, Any]] = field(
        default_factory=list
    )
    # Host-only: one record per D1 director boundary policy evaluation
    # (seer, pardon, secret_traitor_power_end, early_recruit, duel,
    # accomplice_trial, sole_traitor_ultimatum is in the R3 list above).
    director_policy_history: List[Dict[str, Any]] = field(default_factory=list)
    seer_directives: List[SeerDirective] = field(default_factory=list)
    seer_history: List[SeerHistoryRecord] = field(default_factory=list)
    seer_private_knowledge: Dict[str, List[Dict[str, Any]]] = field(
        default_factory=dict
    )
    no_murder_final_transition: NoMurderFinalTransition = field(
        default_factory=NoMurderFinalTransition
    )
    finale: FinaleState = field(default_factory=FinaleState)
    publicly_revealed_role_ids: set[str] = field(default_factory=set)
    # Host-ground-truth evidence. This is deliberately not a public projection.
    murder_decision_history: List[Dict[str, Any]] = field(default_factory=list)
    # UK S4 Secret Traitor (host-only authority). While ``secret_traitor_active``
    # the Traitor ``secret_traitor_id`` knows the regular Traitors, they do not
    # know her, and the audience view is blind to her. The power ends at the
    # director-scheduled ``secret_traitor_power_end_day`` night (or when she or
    # every regular Traitor is gone); she then joins the conclave.
    secret_traitor_id: Optional[str] = None
    secret_traitor_active: bool = False
    secret_traitor_power_end_day: Optional[int] = None
    secret_traitor_record: Optional[Dict[str, Any]] = None
    # Complete per-grant history. Compatibility fields are synchronized mirrors
    # only and never confer protection.
    shield_grants: List[ShieldGrant] = field(default_factory=list)
    # Host-only: private Shield grant_id -> sorted player IDs who know of it
    # (holder plus anyone the holder told). Announced Shields become public.
    shield_knowers: Dict[str, List[str]] = field(default_factory=dict)
    # Host-only audit of each holder's keep/tell/announce decision.
    shield_disclosure_history: List[Dict[str, Any]] = field(default_factory=list)

    # Current phase data
    last_murder_victim: Optional[str] = None
    # Host-only release authority. The display name above remains a lossy
    # compatibility/narration field and must never be used to recover this ID.
    pending_murder_reveal_player_id: Optional[str] = None
    # Lossy compatibility mirror: first pending holder name in stable order.
    shield_holder: Optional[str] = None
    dagger_holder: Optional[str] = None  # Player who won dagger this mission
    seer_holder: Optional[str] = None  # Player who holds Seer power (UK/US S3+)

    # Mission rewards (set during mission phase)
    shield_available: bool = False  # Is shield up for grabs this mission?
    dagger_available: bool = False  # Is dagger up for grabs this mission?

    # Breakfast order tracking (for dramatic entry patterns)
    breakfast_order_history: List[List[str]] = field(
        default_factory=list
    )  # List of player IDs in entry order per day
    last_murder_discussion: List[str] = field(
        default_factory=list
    )  # Player IDs discussed for murder in last Turret

    # Trust matrix snapshots for UI visualization
    trust_snapshots: List[Dict[str, Any]] = field(
        default_factory=list
    )  # Captured after each phase

    # Structured events for UI timeline
    events: List[Dict[str, Any]] = field(
        default_factory=list
    )  # All game events with metadata

    # Voice integration (optional)
    voice_emitter: Optional["VoiceEmitter"] = None
    voice_emit_callback: Optional[Callable[[Any], Coroutine[Any, Any, None]]] = None

    # Event types that trigger voice emission
    VOICE_ENABLED_EVENTS: set = field(
        default_factory=lambda: {
            "MURDER",
            "BANISHMENT",
            "MISSION_COMPLETE",
            "PHASE_CHANGE",
            "RECRUITMENT",
            "SHIELD_AWARDED",
            "DAGGER_USED",
            "GAME_END",
        }
    )

    @property
    def alive_players(self) -> List[Player]:
        """Get list of alive players."""
        return [p for p in self.players if p.alive]

    @property
    def alive_faithful(self) -> List[Player]:
        """Get alive Faithful players."""
        return [p for p in self.alive_players if p.role == Role.FAITHFUL]

    @property
    def alive_traitors(self) -> List[Player]:
        """Get alive Traitor players."""
        return [p for p in self.alive_players if p.role == Role.TRAITOR]

    @property
    def concealed_traitor_ids(self) -> List[str]:
        """Living Traitors hidden from the other Traitors and the audience.

        Only the active, living Secret Traitor; empty in every other game.
        """
        if not self.secret_traitor_active or self.secret_traitor_id is None:
            return []
        player = self.get_player(self.secret_traitor_id)
        if player is None or not player.alive or player.role is not Role.TRAITOR:
            return []
        if not any(other.id != player.id for other in self.alive_traitors):
            return []  # nobody left to hide her from inside the team
        return [player.id]

    def visible_traitor_teammates_for(self, viewer: Player) -> List[Player]:
        """Living Traitor teammates this Traitor viewer is allowed to know."""
        if viewer.id in self.unmet_recruit_ids:
            return []  # an IE night-one recruit meets nobody until it resolves
        concealed = set(self.concealed_traitor_ids)
        return [
            player
            for player in sorted(self.alive_traitors, key=lambda player: player.id)
            if player.id != viewer.id
            and (viewer.id in concealed or player.id not in concealed)
        ]

    def check_win_condition(self) -> Optional[Role]:
        """
        Check if game has ended and who won.
        Returns Role.FAITHFUL, Role.TRAITOR, or None
        """
        if self.finale.status is FinaleStatus.ENDED:
            return self.finale.winner
        return None

    def reset_finale(self) -> None:
        """Clear all finale authority and the consumed B6a boundary."""
        self.finale = FinaleState()
        self.no_murder_final_transition = NoMurderFinalTransition()

    def mark_finale_unresolved(self, reason: str) -> None:
        """Record a bounded stop without inferring either winner."""
        if not isinstance(reason, str) or not reason:
            raise ValueError("An unresolved finale reason is required")
        if self.finale.status is FinaleStatus.ENDED:
            raise ValueError("An ended finale cannot become unresolved")
        self.finale.status = FinaleStatus.UNRESOLVED
        self.finale.terminal_condition = None
        self.finale.winner = None
        self.finale.unresolved_reason = reason

    def get_player(self, player_id: str) -> Optional[Player]:
        """Get player by ID."""
        for player in self.players:
            if player.id == player_id:
                return player
        return None

    def get_player_by_name(self, name: str) -> Optional[Player]:
        """Get player by name."""
        for player in self.players:
            if player.name == name:
                return player
        return None

    def set_pending_murder_reveal(self, player_id: str) -> None:
        """Stage one roster-backed dead player for the next Breakfast reveal."""
        matches = [player for player in self.players if player.id == player_id]
        if len(matches) != 1:
            raise ValueError(
                "Pending murder reveal ID must identify exactly one player"
            )
        if matches[0].alive:
            raise ValueError("Pending murder reveal player must already be dead")
        self.pending_murder_reveal_player_id = matches[0].id
        self.last_murder_victim = matches[0].name

    def clear_pending_murder_reveal(self) -> None:
        """Atomically clear release authority and its compatibility name."""
        self.pending_murder_reveal_player_id = None
        self.last_murder_victim = None

    def schedule_recruitment_directive(
        self,
        *,
        night: int,
        mode: object,
        target_player_id: str,
        enabled: bool,
        early_recruit_enabled: bool = False,
        duel_enabled: bool = False,
        second_target_player_id: Optional[str] = None,
        accomplice_trial_enabled: bool = False,
    ) -> RecruitmentDirective:
        """Validate then atomically queue exactly one host directive for a night.

        ``early_recruit_chooses_murder`` is only accepted when the active
        ruleset enables it (``early_recruit_enabled``) and only for night one.
        ``duel`` likewise needs ``duel_enabled`` and night one, and names two
        distinct living Faithful pleaders (``target_player_id`` and
        ``second_target_player_id``). ``accomplice_trial`` needs
        ``accomplice_trial_enabled``, may run on any night, and names two
        candidates the same way. No other mode takes a second target.
        """
        if (
            self.no_murder_final_transition.active
            or self.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise ValueError("Recruitment is unavailable after the final transition")
        if not enabled:
            raise ValueError("Recruitment is disabled")
        if not isinstance(night, int) or isinstance(night, bool) or night < self.day:
            raise ValueError(
                "Recruitment night must be a current or future integer night"
            )
        try:
            normalized_mode = RecruitmentMode(mode)
        except (TypeError, ValueError):
            raise ValueError(
                "Recruitment mode must be standard, sole_traitor_ultimatum, "
                "early_recruit_chooses_murder, duel or accomplice_trial"
            )
        if normalized_mode is RecruitmentMode.EARLY_RECRUIT_CHOOSES_MURDER:
            if not early_recruit_enabled:
                raise ValueError(
                    "early_recruit_chooses_murder is not enabled by the active ruleset"
                )
            if night != 1:
                raise ValueError("early_recruit_chooses_murder is a night-one offer")
        if normalized_mode is RecruitmentMode.DUEL:
            if not duel_enabled:
                raise ValueError("duel is not enabled by the active ruleset")
            if night != 1:
                raise ValueError("duel is a night-one recruitment")
        elif normalized_mode is RecruitmentMode.ACCOMPLICE_TRIAL:
            if not accomplice_trial_enabled:
                raise ValueError("accomplice_trial is not enabled by the active ruleset")
        elif second_target_player_id is not None:
            raise ValueError(
                "Only a duel or accomplice trial names a second recruitment target"
            )
        if not isinstance(target_player_id, str) or not target_player_id:
            raise ValueError("Recruitment target ID must be a non-empty string")
        if any(directive.night == night for directive in self.recruitment_directives):
            raise ValueError(
                f"A recruitment directive already exists for night {night}"
            )
        second: Optional[str] = None
        if normalized_mode in PAIR_RECRUITMENT_MODES:
            first, second = self._validate_duel_pleaders(
                [target_player_id, second_target_player_id], normalized_mode
            )
            target_player_id = first.id
            second = second.id
        else:
            self._validate_recruitment_participants(normalized_mode, target_player_id)

        directive = RecruitmentDirective(
            directive_id=recruitment_directive_id(
                night, normalized_mode, target_player_id, second
            ),
            night=night,
            mode=normalized_mode,
            target_player_id=target_player_id,
            second_target_player_id=second,
        )
        self.recruitment_directives.append(directive)
        self.recruitment_directives.sort(
            key=lambda item: (item.night, item.directive_id)
        )
        return directive

    def schedule_seer_directive(self, *, day: int, enabled: bool) -> SeerDirective:
        """Validate then atomically schedule the sole relevant Seer mission."""
        if not enabled:
            raise ValueError("Seer is disabled")
        if (
            self.no_murder_final_transition.active
            or self.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise ValueError("Seer cannot be scheduled after the final transition")
        if not isinstance(day, int) or isinstance(day, bool) or day < self.day:
            raise ValueError("Seer day must be a current or future integer day")
        if day == self.day and self.phase not in {
            GamePhase.INIT,
            GamePhase.BREAKFAST,
        }:
            raise ValueError("Seer directive must precede that day's mission")
        if self.seer_directives:
            raise ValueError("A Seer directive already exists")
        directive = SeerDirective(directive_id=f"seer-day-{day:03d}", day=day)
        self.seer_directives.append(directive)
        return directive

    def activate_no_murder_final_transition(self, *, reason: str) -> None:
        """Enter the explicit final-firepit boundary without inferring a winner."""
        if self.no_murder_final_transition.active:
            raise ValueError("No-murder final transition is already active")
        roster = self.validate_no_murder_final_transition_roster(reason=reason)

        transition = self.no_murder_final_transition
        for directive in self.recruitment_directives:
            if directive.status is RecruitmentStatus.PENDING:
                directive.status = RecruitmentStatus.REJECTED
                directive.resolution = {
                    "status": "cancelled_no_murder_final_transition",
                    "reason": reason,
                }
        self.resolve_shields_for_murder_cycle(
            self.day, None, no_attempt_reason="no_murder_final_transition"
        )
        self.clear_pending_murder_reveal()
        transition.active = True
        transition.entry_day = self.day
        transition.surviving_roster_ids = roster
        self.phase = GamePhase.FINAL_FIREPIT

    def validate_no_murder_final_transition_roster(self, *, reason: str) -> List[str]:
        """Record and validate finale-entry roster before any private interaction."""
        roster = sorted(player.id for player in self.alive_players)
        transition = self.no_murder_final_transition
        transition.observed_roster_ids = roster
        transition.target_match = len(roster) == transition.target_roster
        transition.transition_reason = reason
        transition.winner = None
        if len(roster) > transition.target_roster:
            raise ValueError("Finale entry is premature above the target roster")
        if len(roster) < 2:
            raise ValueError("Finale entry roster is below the recoverable minimum")
        return roster

    def _validate_duel_pleaders(
        self, pleader_ids: object, mode: RecruitmentMode = RecruitmentMode.DUEL
    ) -> tuple[Player, Player]:
        """Two distinct living Faithful candidates and at least one living Traitor.

        Used by both pair modes (duel pleaders, accomplice-trial candidates).
        Returns the candidates sorted by player ID. Shared by scheduling and
        night execution.
        """
        if (
            not isinstance(pleader_ids, (list, tuple))
            or len(pleader_ids) != 2
            or not all(isinstance(pid, str) and pid for pid in pleader_ids)
        ):
            raise ValueError(f"A {mode.value} needs exactly two candidate IDs")
        if pleader_ids[0] == pleader_ids[1]:
            raise ValueError(f"{mode.value} candidates must be two distinct players")
        players = [
            self._validate_recruitment_participants(mode, pid)
            for pid in sorted(pleader_ids)
        ]
        return players[0], players[1]

    def _validate_recruitment_participants(
        self, mode: RecruitmentMode, target_player_id: str
    ) -> Player:
        """Validate live host truth shared by scheduling and night execution."""
        target = self.get_player(target_player_id)
        if target is None:
            raise ValueError("Recruitment target must be a known player")
        if not target.alive:
            raise ValueError("Recruitment target must be alive")
        if target.role is not Role.FAITHFUL:
            raise ValueError("Recruitment target must be Faithful")
        traitor_count = len(self.alive_traitors)
        if traitor_count == 0:
            raise ValueError("Recruitment requires at least one living Traitor")
        if mode is RecruitmentMode.STANDARD and traitor_count <= 1:
            raise ValueError(
                "Standard recruitment requires more than one living Traitor"
            )
        if mode is RecruitmentMode.SOLE_TRAITOR_ULTIMATUM and traitor_count != 1:
            raise ValueError(
                "Sole-Traitor ultimatum requires exactly one living Traitor"
            )
        return target

    @staticmethod
    def _shield_sort_key(grant: ShieldGrant) -> tuple[int, str, str]:
        return (grant.designated_murder_day, grant.holder_id, grant.grant_id)

    def _synchronize_shield_mirrors(self) -> None:
        """Derive legacy singleton/boolean fields from pending grant authority."""
        pending_holders = {
            grant.holder_id
            for grant in self.shield_grants
            if grant.status is ShieldGrantStatus.PENDING
        }
        for player in self.players:
            player.has_shield = player.id in pending_holders
        pending = sorted(
            (
                grant
                for grant in self.shield_grants
                if grant.status is ShieldGrantStatus.PENDING
            ),
            key=self._shield_sort_key,
        )
        first = self.get_player(pending[0].holder_id) if pending else None
        self.shield_holder = first.name if first else None

    def apply_shield_grants(
        self,
        requests: object,
        *,
        awarded_day: int,
        maximum_holders: int,
        enabled: bool = True,
    ) -> List[ShieldGrant]:
        """Validate then atomically append a deterministic Shield grant batch."""
        if (
            self.no_murder_final_transition.active
            or self.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise ValueError("Shield grants are unavailable during the final firepit")
        if not enabled:
            self._synchronize_shield_mirrors()
            return []
        if not isinstance(requests, (list, tuple)):
            raise ValueError("Shield grant batch must be a list or tuple")
        if not isinstance(awarded_day, int) or isinstance(awarded_day, bool):
            raise ValueError("Shield award day must be an integer")
        if not isinstance(maximum_holders, int) or maximum_holders < 0:
            raise ValueError("Shield holder maximum must be a non-negative integer")

        validated: List[ShieldGrantRequest] = []
        seen: set[tuple[int, str]] = set()
        existing = {
            (grant.designated_murder_day, grant.holder_id)
            for grant in self.shield_grants
        }
        for candidate in requests:
            if not isinstance(candidate, ShieldGrantRequest):
                raise ValueError("Malformed Shield grant request")
            if not isinstance(candidate.holder_id, str) or not candidate.holder_id:
                raise ValueError("Shield holder ID must be a non-empty string")
            holder = self.get_player(candidate.holder_id)
            if holder is None or not holder.alive:
                raise ValueError("Shield holder must be a living known player")
            try:
                visibility = ShieldVisibility(candidate.visibility)
            except (TypeError, ValueError):
                raise ValueError("Shield visibility must be public or private")
            designated = candidate.designated_murder_day
            if not isinstance(designated, int) or isinstance(designated, bool):
                raise ValueError("Designated murder day must be an integer")
            if designated < awarded_day:
                raise ValueError("Designated murder day cannot precede award day")
            identity = (designated, candidate.holder_id)
            if identity in seen or identity in existing:
                raise ValueError("Duplicate Shield holder for designated cycle")
            seen.add(identity)
            validated.append(
                ShieldGrantRequest(
                    holder_id=candidate.holder_id,
                    designated_murder_day=designated,
                    visibility=visibility,
                )
            )

        per_cycle: Dict[int, int] = {}
        for grant in self.shield_grants:
            if grant.status is ShieldGrantStatus.PENDING:
                per_cycle[grant.designated_murder_day] = (
                    per_cycle.get(grant.designated_murder_day, 0) + 1
                )
        for candidate in validated:
            day = candidate.designated_murder_day
            per_cycle[day] = per_cycle.get(day, 0) + 1
            if per_cycle[day] > maximum_holders:
                raise ValueError("Shield holder maximum exceeded for murder cycle")

        additions = [
            ShieldGrant(
                grant_id=(
                    f"shield-{awarded_day:03d}-{candidate.designated_murder_day:03d}-"
                    f"{candidate.holder_id}"
                ),
                holder_id=candidate.holder_id,
                awarded_day=awarded_day,
                designated_murder_day=candidate.designated_murder_day,
                visibility=candidate.visibility,
            )
            for candidate in sorted(
                validated,
                key=lambda item: (item.designated_murder_day, item.holder_id),
            )
        ]
        self.shield_grants.extend(additions)
        self.shield_grants.sort(key=self._shield_sort_key)
        self._synchronize_shield_mirrors()

        for grant in additions:
            holder = self.get_player(grant.holder_id)
            if grant.visibility is ShieldVisibility.PUBLIC:
                self.add_event(
                    "SHIELD_AWARDED",
                    "mission",
                    target=grant.holder_id,
                    data={
                        "visibility": "public",
                        "holder_id": grant.holder_id,
                        "holder_name": holder.name if holder else grant.holder_id,
                        "designated_murder_day": grant.designated_murder_day,
                    },
                    narrative=(
                        f"{holder.name if holder else grant.holder_id} received a Shield."
                    ),
                )
            else:
                self.add_event(
                    "SHIELD_AWARDED",
                    "mission",
                    data={"visibility": "private"},
                    narrative="A Shield was awarded privately.",
                )
        return additions

    def active_shield_grant_for(
        self, holder_id: str, murder_day: int
    ) -> Optional[ShieldGrant]:
        """Return authoritative protection for exactly one designated cycle."""
        return next(
            (
                grant
                for grant in sorted(self.shield_grants, key=self._shield_sort_key)
                if grant.holder_id == holder_id
                and grant.designated_murder_day == murder_day
                and grant.status is ShieldGrantStatus.PENDING
            ),
            None,
        )

    def pending_shield_grants(
        self, murder_day: Optional[int] = None
    ) -> List[ShieldGrant]:
        """Return stable pending authority, optionally for one murder cycle."""
        return [
            grant
            for grant in sorted(self.shield_grants, key=self._shield_sort_key)
            if grant.status is ShieldGrantStatus.PENDING
            and (murder_day is None or grant.designated_murder_day == murder_day)
        ]

    def active_shield_holder_ids(self, murder_day: int) -> List[str]:
        """Return stable holder IDs protected in the designated murder cycle."""
        return [grant.holder_id for grant in self.pending_shield_grants(murder_day)]

    def resolve_shields_for_murder_cycle(
        self,
        murder_day: int,
        selected_target_id: Optional[str],
        *,
        no_attempt_reason: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Consume target protection and expire every other current-cycle grant."""
        resolved: List[ShieldGrant] = []
        protected = False
        for grant in sorted(self.shield_grants, key=self._shield_sort_key):
            if (
                grant.status is not ShieldGrantStatus.PENDING
                or grant.designated_murder_day != murder_day
            ):
                continue
            if selected_target_id == grant.holder_id and not protected:
                grant.status = ShieldGrantStatus.CONSUMED
                grant.resolution_reason = "protected_murder_attempt"
                protected = True
            else:
                grant.status = ShieldGrantStatus.EXPIRED
                grant.resolution_reason = (
                    no_attempt_reason or "cycle_completed_not_targeted"
                )
            grant.resolution_day = murder_day
            resolved.append(grant)
        self._synchronize_shield_mirrors()
        return [grant.to_dict() for grant in resolved]

    def public_shield_grants(self) -> List[Dict[str, Any]]:
        """Return pending public grants safe for contestant/public projection."""
        return [
            grant.to_dict()
            for grant in sorted(self.shield_grants, key=self._shield_sort_key)
            if grant.status is ShieldGrantStatus.PENDING
            and grant.visibility is ShieldVisibility.PUBLIC
        ]

    def private_knowledge_for(self, viewer_id: str) -> Dict[str, Any]:
        """Return authoritative role knowledge bounded to one contestant.

        The result is derived from current roles and alive state rather than cached,
        so recruitment and elimination changes are reflected immediately. Unknown
        viewers fail closed.
        """
        viewer = self.get_player(viewer_id)
        if viewer is None:
            return {}

        knowledge: Dict[str, Any] = {
            "own_role": {
                "id": viewer.id,
                "name": viewer.name,
                "role": viewer.role.value,
            }
        }
        visible_shields = self.public_shield_grants() + [
            grant.to_dict()
            for grant in sorted(self.shield_grants, key=self._shield_sort_key)
            if grant.status is ShieldGrantStatus.PENDING
            and grant.visibility is ShieldVisibility.PRIVATE
            and (
                grant.holder_id == viewer.id
                or viewer.id in self.shield_knowers.get(grant.grant_id, ())
            )
        ]
        if visible_shields:
            knowledge["shield_grants"] = visible_shields
        if (
            viewer.alive
            and viewer.role == Role.TRAITOR
            and viewer.id not in self.unmet_recruit_ids
        ):
            # A regular Traitor never learns the active Secret Traitor. A
            # night-one IE recruit learns nobody until her first night ends.
            knowledge["living_traitor_teammates"] = [
                {"id": player.id, "name": player.name}
                for player in self.visible_traitor_teammates_for(viewer)
            ]
            if viewer.id in self.concealed_traitor_ids:
                knowledge["secret_traitor"] = {"active": True}
        if viewer.id in self.seer_private_knowledge:
            knowledge["seer_reveals"] = [
                dict(reveal) for reveal in self.seer_private_knowledge[viewer.id]
            ]
        return knowledge

    def add_event(
        self,
        event_type: str,
        phase: str,
        actor: Optional[str] = None,
        target: Optional[str] = None,
        data: Optional[Dict[str, Any]] = None,
        narrative: Optional[str] = None,
    ) -> None:
        """
        Record a structured game event for UI timeline.

        Also emits voice events for significant game moments if voice_emitter
        is configured. Voice-enabled event types are defined in VOICE_ENABLED_EVENTS.

        Args:
            event_type: Type of event (MURDER, BANISHMENT, VOTE_TALLY, MISSION_COMPLETE, etc.)
            phase: Game phase (breakfast, mission, social, roundtable, turret)
            actor: Player ID who performed the action (optional)
            target: Player ID who was affected (optional)
            data: Additional structured data for the event
            narrative: Human-readable description
        """
        safe_data = dict(data or {})
        if safe_data.get("role_revealed") is False:
            safe_data.pop("role", None)
        event = {
            "day": self.day,
            "phase": phase,
            "type": event_type,
            "actor": actor,
            "target": target,
            "data": safe_data,
            "narrative": narrative,
        }
        self.events.append(event)

        # Emit voice event if configured and event type is voice-enabled
        if self.voice_emitter and event_type in self.VOICE_ENABLED_EVENTS and narrative:
            self._queue_voice_event(event_type, phase, narrative, safe_data)

    def _queue_voice_event(
        self,
        event_type: str,
        phase: str,
        narrative: str,
        data: Dict[str, Any],
    ) -> None:
        """Queue a voice event for emission (sync wrapper for async emit).

        Args:
            event_type: Type of game event
            phase: Game phase
            narrative: Text to synthesize
            data: Event metadata
        """
        if not self.voice_emitter:
            return

        try:
            from ..voice.voice_emitter import VoiceEvent, VoiceEventType, EmotionHint

            # Map event types to voice event types
            type_map = {
                "MURDER": VoiceEventType.EVENT_MURDER,
                "BANISHMENT": VoiceEventType.EVENT_BANISHMENT,
                "MISSION_COMPLETE": VoiceEventType.EVENT_MISSION_COMPLETE,
                "RECRUITMENT": VoiceEventType.EVENT_RECRUITMENT,
                "SHIELD_AWARDED": VoiceEventType.EVENT_SHIELD,
                "DAGGER_USED": VoiceEventType.EVENT_DAGGER,
                "GAME_END": VoiceEventType.SYSTEM_GAME_END,
                "PHASE_CHANGE": VoiceEventType.SYSTEM_PHASE_TRANSITION,
            }
            voice_type = type_map.get(event_type, VoiceEventType.NARRATOR)

            # Determine emotion from event type
            emotion_map = {
                "MURDER": EmotionHint.SOMBER,
                "BANISHMENT": EmotionHint.DRAMATIC,
                "MISSION_COMPLETE": EmotionHint.NEUTRAL,
                "GAME_END": EmotionHint.TRIUMPHANT,
            }
            emotion = emotion_map.get(event_type, EmotionHint.NEUTRAL)

            voice_event = VoiceEvent(
                event_type=voice_type,
                text=narrative,
                speaker_id="narrator",
                speaker_name="The Host",
                emotion=emotion,
                day=self.day,
                phase=phase,
                priority=3,  # Medium-high priority for game events
                metadata={"game_event_type": event_type, **data},
            )

            # Use callback if provided (for async contexts)
            if self.voice_emit_callback:
                import asyncio

                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(self.voice_emit_callback(voice_event))
                except RuntimeError:
                    # No running loop, use synchronous approach
                    asyncio.run(self.voice_emitter.emit(voice_event))
            else:
                # Try to emit directly (works if emitter.emit is sync-compatible)
                import asyncio

                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(self.voice_emitter.emit(voice_event))
                except RuntimeError:
                    # No running loop - queue for later
                    pass

        except Exception as e:
            # Voice emission should never break game logic
            print(f"Warning: Failed to queue voice event: {e}")

    def capture_trust_snapshot(self, phase: str) -> Dict[str, Any]:
        """
        Capture current trust matrix state for UI export.

        Creates a snapshot of all alive players' suspicion scores,
        useful for visualizing trust evolution over the game timeline.

        Args:
            phase: Current game phase (breakfast, mission, social, roundtable, turret)

        Returns:
            Dict with day, phase, and nested matrix of suspicion scores
        """
        if not self.trust_matrix:
            return {"day": self.day, "phase": phase, "matrix": {}}

        matrix_data = {}
        for observer in self.alive_players:
            matrix_data[observer.id] = {}
            for (
                target
            ) in self.players:  # Include all players (even dead) for historical context
                if target.id != observer.id:
                    matrix_data[observer.id][target.id] = (
                        self.trust_matrix.get_suspicion(observer.id, target.id)
                    )

        snapshot = {
            "day": self.day,
            "phase": phase,
            "alive_count": len(self.alive_players),
            "matrix": matrix_data,
        }

        # Auto-append to history
        self.trust_snapshots.append(snapshot)

        return snapshot

    def to_export_dict(self) -> Dict[str, Any]:
        """
        Export complete game state for UI visualization.

        This is the canonical export method that ensures all data
        needed by the TraitorSim UI is included in the JSON output.

        Returns:
            Dict containing all game data suitable for JSON serialization
        """
        return {
            "day": self.day,
            "phase": (
                self.phase.value if hasattr(self.phase, "value") else str(self.phase)
            ),
            "prize_pot": self.prize_pot,
            "phase_cursor": self.export_phase_cursor(),
            "lifecycle_result": self.lifecycle_result,
            "game_end_announcement_completed": bool(
                self.game_end_announcement_completed
            ),
            "game_ended_published": bool(self.game_ended_published),
            "prize_award": (
                dict(self.prize_award) if self.prize_award is not None else None
            ),
            "prize_adjustment_history": [
                dict(record) for record in self.prize_adjustment_history
            ],
            "pardon_record": (
                dict(self.pardon_record) if self.pardon_record is not None else None
            ),
            "players": {
                p.id: {
                    "id": p.id,
                    "name": p.name,
                    "role": p.role.value if hasattr(p.role, "value") else str(p.role),
                    "alive": p.alive,
                    "has_shield": p.has_shield,
                    "has_dagger": p.has_dagger,
                    "has_seer": p.has_seer,
                    "was_recruited": p.was_recruited,
                    # Archetype and persona data
                    "archetype_id": p.archetype_id,
                    "archetype_name": p.archetype_name,
                    "backstory": p.backstory,
                    "strategic_profile": p.strategic_profile,
                    "demographics": p.demographics,
                    # OCEAN personality traits
                    "personality": {
                        "openness": p.personality.get("openness", 0.5),
                        "conscientiousness": p.personality.get(
                            "conscientiousness", 0.5
                        ),
                        "extraversion": p.personality.get("extraversion", 0.5),
                        "agreeableness": p.personality.get("agreeableness", 0.5),
                        "neuroticism": p.personality.get("neuroticism", 0.5),
                    },
                    # Mission stats
                    "stats": {
                        "intellect": p.stats.get("intellect", 0.5),
                        "dexterity": p.stats.get("dexterity", 0.5),
                        "social_influence": p.stats.get("social_influence", 0.5),
                        "composure": p.stats.get("composure", 0.5),
                    },
                }
                for p in self.players
            },
            "murdered_players": self.murdered_players,
            "banished_players": self.banished_players,
            "recruited_players": self.recruited_players,
            "recruitment_directives": [
                directive.to_dict()
                for directive in sorted(
                    self.recruitment_directives,
                    key=lambda item: (item.night, item.directive_id),
                )
            ],
            "recruitment_history": self.recruitment_history,
            "last_traitor_banishment_day": self.last_traitor_banishment_day,
            "director_recruitment_policy_history": (
                self.director_recruitment_policy_history
            ),
            "director_policy_history": self.director_policy_history,
            "seer_directives": [
                directive.to_dict() for directive in self.seer_directives
            ],
            "seer_history": [record.to_dict() for record in self.seer_history],
            "seer_private_knowledge": self.seer_private_knowledge,
            "no_murder_final_transition": self.no_murder_final_transition.to_dict(),
            "finale": self.finale.to_dict(),
            "publicly_revealed_role_ids": sorted(self.publicly_revealed_role_ids),
            "vote_history": self.vote_history,
            "ballot_round_history": self.ballot_round_history,
            "roundtable_statement_history": self.roundtable_statement_history,
            "vote_explanation_history": self.vote_explanation_history,
            "public_day_record": self.public_day_record,
            "game_seed": self.game_seed,
            "murder_decision_history": self.murder_decision_history,
            "secret_traitor": self.secret_traitor_record,
            "shield_grants": [
                grant.to_dict()
                for grant in sorted(self.shield_grants, key=self._shield_sort_key)
            ],
            "shield_knowers": self.shield_knowers,
            "shield_disclosure_history": self.shield_disclosure_history,
            "breakfast_order_history": self.breakfast_order_history,
            "trust_snapshots": self.trust_snapshots,
            "events": self.events,
            "shield_holder": self.shield_holder,
            "dagger_holder": self.dagger_holder,
            "seer_holder": self.seer_holder,
        }

    def restore_phase_cursor(
        self,
        cursor_data: object,
        *,
        max_days: Optional[int] = None,
        expected_ruleset_id: Optional[str] = None,
        expected_ruleset_version: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Strictly validate and install a phase-graph cursor dict.

        This does not reconstruct the full GameState. Callers must already hold
        an authoritative in-memory state; this only restores the lifecycle
        resumption boundary. When ``max_days`` is provided, READY cursors whose
        day exceeds that bound are rejected unless they are exactly the
        graph-produced MAX_DAYS_UNRESOLVED boundary for that bound. The
        cursor must be bound to the expected ruleset identity (default
        ``uk_s3``); engines pass their game-selected ruleset.
        """
        from .phase_graph import (
            UK_S3_RULESET_ID,
            UK_S3_RULESET_VERSION,
            cursor_from_mapping,
        )

        cursor = cursor_from_mapping(
            cursor_data,
            max_days=max_days,
            expected_ruleset_id=expected_ruleset_id or UK_S3_RULESET_ID,
            expected_ruleset_version=expected_ruleset_version
            or UK_S3_RULESET_VERSION,
        )
        payload = cursor.to_dict()
        self.phase_cursor = payload
        self.day = cursor.day
        return payload

    def export_phase_cursor(self) -> Optional[Dict[str, Any]]:
        """Return a deep JSON-safe copy of the installed phase cursor, if any."""
        if self.phase_cursor is None:
            return None
        from .phase_graph import cursor_from_mapping

        # The installed cursor was bound to its ruleset when restored/stored;
        # export re-validates structure against that same bound identity.
        raw = self.phase_cursor
        ruleset_id = raw.get("ruleset_id") if isinstance(raw, dict) else None
        ruleset_version = raw.get("ruleset_version") if isinstance(raw, dict) else None
        if not isinstance(ruleset_id, str) or not isinstance(ruleset_version, str):
            # Fail closed through the strict validator's own error path.
            return cursor_from_mapping(raw).to_dict()
        # to_dict() rebuilds nested lists so callers cannot alias authoritative state.
        return cursor_from_mapping(
            raw,
            expected_ruleset_id=ruleset_id,
            expected_ruleset_version=ruleset_version,
        ).to_dict()

    def restore_lifecycle_authority(
        self,
        *,
        lifecycle_result: object,
        game_end_announcement_completed: object,
        game_ended_published: object,
    ) -> None:
        """Strictly install persisted GAME_END publication authority."""
        if lifecycle_result not in {None, "FAITHFUL", "TRAITOR", "UNRESOLVED"}:
            raise ValueError("lifecycle_result must be null or an authoritative result")
        if type(game_end_announcement_completed) is not bool:
            raise ValueError("game_end_announcement_completed must be a boolean")
        if type(game_ended_published) is not bool:
            raise ValueError("game_ended_published must be a boolean")
        if game_ended_published and not game_end_announcement_completed:
            raise ValueError("published GAME_END requires completed announcement")
        if game_end_announcement_completed and lifecycle_result not in {
            "FAITHFUL",
            "TRAITOR",
        }:
            raise ValueError("completed GAME_END announcement requires a winner result")
        normalized_result: Optional[str] = (
            lifecycle_result if isinstance(lifecycle_result, str) else None
        )
        self.lifecycle_result = normalized_result
        self.game_end_announcement_completed = game_end_announcement_completed
        self.game_ended_published = game_ended_published


def apply_shield_disclosure(
    state: "GameState", grant_id: str, mode: str, told_ids: List[str]
) -> Dict[str, Any]:
    """Apply a holder's disclosure of a pending private Shield.

    ``keep_secret`` changes nothing; ``tell`` adds living players to the
    grant's knower set; ``announce`` makes the grant public. Returns a
    host-only audit record.
    """
    grant = next((g for g in state.shield_grants if g.grant_id == grant_id), None)
    if (
        grant is None
        or grant.status is not ShieldGrantStatus.PENDING
        or grant.visibility is not ShieldVisibility.PRIVATE
    ):
        raise ValueError("No pending private Shield to disclose")
    if mode not in {"keep_secret", "tell", "announce"}:
        raise ValueError("Unknown Shield disclosure mode")
    knowers = set(state.shield_knowers.get(grant_id, [])) | {grant.holder_id}
    told: List[str] = []
    if mode == "tell":
        for player_id in told_ids:
            player = state.get_player(player_id)
            if player is None or not player.alive or player_id == grant.holder_id:
                raise ValueError("Shield can only be told to other living players")
            told.append(player_id)
        knowers |= set(told)
    if mode == "announce":
        grant.visibility = ShieldVisibility.PUBLIC
        holder = state.get_player(grant.holder_id)
        state.add_event(
            "SHIELD_ANNOUNCED",
            "mission",
            target=grant.holder_id,
            data={"visibility": "public", "holder_id": grant.holder_id},
            narrative=f"{holder.name if holder else grant.holder_id} revealed a Shield.",
        )
    state.shield_knowers[grant_id] = sorted(knowers)
    return {
        "grant_id": grant_id,
        "holder_id": grant.holder_id,
        "mode": mode,
        "told_ids": sorted(told),
    }


def turret_known_shield_holders(state: "GameState", viewer_id: str) -> List[Dict[str, Any]]:
    """Pending Shields a Traitor can raise at the turret tonight.

    The viewer's own knowledge plus anything a visible living teammate knows
    (shared in conversation). Never includes Shields nobody on the team knows.
    """
    own = state.private_knowledge_for(viewer_id)
    viewers = [viewer_id] + [t["id"] for t in own.get("living_traitor_teammates", [])]
    seen: Dict[str, Dict[str, Any]] = {}
    for vid in viewers:
        for grant in state.private_knowledge_for(vid).get("shield_grants", []):
            if grant.get("status") != "pending":
                continue
            holder = state.get_player(grant.get("holder_id"))
            if holder is None or not holder.alive:
                continue
            item = seen.setdefault(
                holder.id,
                {
                    "id": holder.id,
                    "name": holder.name,
                    "public": grant.get("visibility") == "public",
                    "designated_murder_day": grant.get("designated_murder_day"),
                },
            )
            item["public"] = item["public"] or grant.get("visibility") == "public"
    return sorted(seen.values(), key=lambda item: item["id"])

"""Evidence-scoped production mechanics packs.

Pure deterministic authority for the directly observed UK S2E6 poisoned-chalice
objective and AU S2E9 route/alarm/extraction mission.  These packs are not
selected by the UK S3 season runtime.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional, Sequence, Tuple, cast


class ProductionMechanicsError(ValueError):
    """Fail-closed mechanics validation or transition error."""


class MechanicsKind(str, Enum):
    COVERT_OBJECTIVE = "covert_objective"
    ROUTE_EXTRACTION_MISSION = "route_extraction_mission"


class ActorRole(str, Enum):
    FAITHFUL = "faithful"
    TRAITOR = "traitor"


class CovertStatus(str, Enum):
    INSTRUCTED = "instructed"
    PROP_LOCATED = "prop_located"
    PUBLIC_CIRCULATION = "public_circulation"
    RESOLVED = "resolved"
    EXPOSED = "exposed"
    EXPIRED = "expired"


class CovertEventKind(str, Enum):
    PROP_LOCATED = "prop_located"
    CUSTODY_TRANSFER = "custody_transfer"
    PROP_CIRCULATED = "prop_circulated"
    LIPS_TOUCH_PROP = "lips_touch_prop"
    TASK_EXPOSED = "task_exposed"
    TASK_EXPIRED = "task_expired"


class MissionStage(str, Enum):
    BRIEFED = "briefed"
    ROUTE_ACTIVE = "route_active"
    GATED_PROGRESS = "gated_progress"
    FINAL_PICKUP_AVAILABLE = "final_pickup_available"
    ALARM_ARMED = "alarm_armed"
    EXTRACTION_ACTIVE = "extraction_active"
    HOST_TRANSPORT = "host_transport"
    COMPLETE = "complete"


class MissionEventKind(str, Enum):
    START_ROUTE = "start_route"
    COMPLETE_GATE = "complete_gate"
    REMOVE_FINAL_PICKUP = "remove_final_pickup"
    START_EXTRACTION_FROM_ALARM = "start_extraction_from_alarm"
    HOST_TRANSPORT = "host_transport"
    COMPLETE_EXTRACTION = "complete_extraction"


_TERMINAL_COVERT = frozenset(
    {CovertStatus.RESOLVED, CovertStatus.EXPOSED, CovertStatus.EXPIRED}
)
TRIGGER_FIRST_FAITHFUL_LIPS = "first_faithful_lips_touch_poisoned_chalice"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ProductionMechanicsError(message)


def _nonempty(value: object, field: str) -> str:
    _require(isinstance(value, str) and bool(value.strip()), f"{field} must be a non-empty string")
    return cast(str, value)


def _ids(values: Sequence[str], field: str, *, allow_empty: bool = False) -> Tuple[str, ...]:
    _require(not isinstance(values, (str, bytes)), f"{field} must be an array")
    result = tuple(values)
    if not allow_empty:
        _require(bool(result), f"{field} must not be empty")
    _require(all(isinstance(v, str) and bool(v.strip()) for v in result), f"{field} entries must be non-empty strings")
    _require(len(set(result)) == len(result), f"{field} entries must be unique")
    return result


def _strict_keys(data: Mapping[str, Any], expected: set[str], label: str) -> None:
    keys = set(data)
    _require(keys == expected, f"{label} fields mismatch: missing={sorted(expected-keys)} unknown={sorted(keys-expected)}")


@dataclass(frozen=True)
class CovertPolicy:
    trigger_predicate: str

    def validate(self) -> None:
        _require(
            self.trigger_predicate == TRIGGER_FIRST_FAITHFUL_LIPS,
            "unsupported covert trigger predicate",
        )


@dataclass(frozen=True)
class RouteMissionPolicy:
    map_id: str
    ordered_gate_ids: Tuple[str, ...]
    final_pickup_prop_instance_id: str
    host_actor_id: str
    extraction_destination: str
    allowed_occupant_ids: Tuple[str, ...]

    def validate(self) -> None:
        _nonempty(self.map_id, "map_id")
        _ids(self.ordered_gate_ids, "ordered_gate_ids")
        _nonempty(self.final_pickup_prop_instance_id, "final_pickup_prop_instance_id")
        _nonempty(self.host_actor_id, "host_actor_id")
        _nonempty(self.extraction_destination, "extraction_destination")
        occupants = _ids(self.allowed_occupant_ids, "allowed_occupant_ids")
        _require(self.host_actor_id not in occupants, "host cannot be an extraction occupant")


@dataclass(frozen=True)
class ProductionMechanicsPack:
    pack_id: str
    version: str
    kind: MechanicsKind
    territory: str
    series: int
    episode: int
    validated: bool
    covert: Optional[CovertPolicy] = None
    mission: Optional[RouteMissionPolicy] = None

    def validate(self) -> None:
        _nonempty(self.pack_id, "pack_id")
        _nonempty(self.version, "version")
        _nonempty(self.territory, "territory")
        _require(type(self.series) is int and self.series > 0, "series must be positive")
        _require(type(self.episode) is int and self.episode > 0, "episode must be positive")
        _require(self.validated is True, "only validated mechanics packs may be admitted")
        if self.kind is MechanicsKind.COVERT_OBJECTIVE:
            _require(self.covert is not None and self.mission is None, "covert pack shape invalid")
            if self.covert is None:
                raise ProductionMechanicsError("covert policy missing")
            self.covert.validate()
        elif self.kind is MechanicsKind.ROUTE_EXTRACTION_MISSION:
            _require(self.mission is not None and self.covert is None, "mission pack shape invalid")
            if self.mission is None:
                raise ProductionMechanicsError("mission policy missing")
            self.mission.validate()
        else:
            raise ProductionMechanicsError("unsupported mechanics kind")


UK_S2E06_POISONED_CHALICE = ProductionMechanicsPack(
    pack_id="uk_s2e06_poisoned_chalice",
    version="1.0.0",
    kind=MechanicsKind.COVERT_OBJECTIVE,
    territory="UK",
    series=2,
    episode=6,
    validated=True,
    covert=CovertPolicy(trigger_predicate=TRIGGER_FIRST_FAITHFUL_LIPS),
)

AU_S2E09_ROUTE_ALARM_EXTRACTION = ProductionMechanicsPack(
    pack_id="au_s2e09_route_alarm_extraction",
    version="1.0.0",
    kind=MechanicsKind.ROUTE_EXTRACTION_MISSION,
    territory="AU",
    series=2,
    episode=9,
    validated=True,
    mission=RouteMissionPolicy(
        map_id="au_s2e09_physical_route_map",
        ordered_gate_ids=("route_gate_1", "route_gate_2", "final_pickup_gate"),
        final_pickup_prop_instance_id="au_s2e09_final_stakes_prop",
        host_actor_id="host",
        extraction_destination="au_s2e09_escape_destination",
        allowed_occupant_ids=("team_a", "team_b", "team_c"),
    ),
)


def admit_production_mechanics_pack(pack: ProductionMechanicsPack) -> ProductionMechanicsPack:
    pack.validate()
    return pack


_ADMITTED = {
    pack.pack_id: admit_production_mechanics_pack(pack)
    for pack in (UK_S2E06_POISONED_CHALICE, AU_S2E09_ROUTE_ALARM_EXTRACTION)
}
ADMITTED_PRODUCTION_MECHANICS_PACKS: Mapping[str, ProductionMechanicsPack] = MappingProxyType(_ADMITTED)


def get_admitted_production_mechanics_pack(pack_id: str) -> ProductionMechanicsPack:
    _nonempty(pack_id, "pack_id")
    try:
        return ADMITTED_PRODUCTION_MECHANICS_PACKS[pack_id]
    except KeyError as exc:
        raise ProductionMechanicsError(f"unknown mechanics pack: {pack_id!r}") from exc


@dataclass(frozen=True)
class PropCustodyEntry:
    sequence: int
    event_id: str
    prop_instance_id: str
    prior_custodian_id: Optional[str]
    new_custodian_id: str
    location_id: str

    def validate(self) -> None:
        _require(type(self.sequence) is int and self.sequence > 0, "custody sequence must be positive")
        _nonempty(self.event_id, "custody event_id")
        _nonempty(self.prop_instance_id, "custody prop_instance_id")
        if self.prior_custodian_id is not None:
            _nonempty(self.prior_custodian_id, "prior_custodian_id")
        _nonempty(self.new_custodian_id, "new_custodian_id")
        _nonempty(self.location_id, "custody location_id")
        _require(self.prior_custodian_id != self.new_custodian_id, "custody transfer must change custodian")

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "event_id": self.event_id,
            "prop_instance_id": self.prop_instance_id,
            "prior_custodian_id": self.prior_custodian_id,
            "new_custodian_id": self.new_custodian_id,
            "location_id": self.location_id,
        }

    @classmethod
    def from_dict(cls, data: object) -> "PropCustodyEntry":
        _require(isinstance(data, Mapping), "custody entry must be an object")
        mapping = cast(Mapping[str, Any], data)
        _strict_keys(mapping, {"sequence", "event_id", "prop_instance_id", "prior_custodian_id", "new_custodian_id", "location_id"}, "custody")
        entry = cls(**dict(mapping))
        entry.validate()
        return entry


@dataclass(frozen=True)
class PublicWorldFact:
    sequence: int
    event_id: str
    kind: str
    actor_id: Optional[str]
    target_id: Optional[str]
    prop_instance_id: Optional[str]
    location_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "event_id": self.event_id,
            "kind": self.kind,
            "actor_id": self.actor_id,
            "target_id": self.target_id,
            "prop_instance_id": self.prop_instance_id,
            "location_id": self.location_id,
        }


@dataclass(frozen=True)
class WitnessAttribution:
    witness_id: str
    event_id: str
    observed_actor_id: Optional[str]
    target_id: Optional[str]
    prop_instance_id: str
    location_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "witness_id": self.witness_id,
            "event_id": self.event_id,
            "observed_actor_id": self.observed_actor_id,
            "target_id": self.target_id,
            "prop_instance_id": self.prop_instance_id,
            "location_id": self.location_id,
        }


@dataclass(frozen=True)
class CovertEvent:
    sequence: int
    event_id: str
    kind: CovertEventKind
    actor_id: Optional[str]
    target_id: Optional[str]
    prop_instance_id: str
    location_id: str
    direct_witness_ids: Tuple[str, ...] = ()
    prior_custodian_id: Optional[str] = None
    new_custodian_id: Optional[str] = None

    def validate(self) -> None:
        _require(type(self.sequence) is int and self.sequence > 0, "event sequence must be positive")
        _nonempty(self.event_id, "event_id")
        _require(isinstance(self.kind, CovertEventKind), "unknown covert event kind")
        if self.actor_id is not None:
            _nonempty(self.actor_id, "actor_id")
        if self.target_id is not None:
            _nonempty(self.target_id, "target_id")
        _nonempty(self.prop_instance_id, "prop_instance_id")
        _nonempty(self.location_id, "location_id")
        _ids(self.direct_witness_ids, "direct_witness_ids", allow_empty=True)


@dataclass(frozen=True)
class CovertObjectiveState:
    objective_id: str
    policy_id: str
    status: CovertStatus
    designated_prop_instance_id: str
    instruction_actor_ids: Tuple[str, ...]
    current_custodian_id: Optional[str] = None
    victim_id: Optional[str] = None
    last_sequence: int = 0
    seen_event_ids: Tuple[str, ...] = ()
    provenance: Tuple[PropCustodyEntry, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "objective_id": self.objective_id,
            "policy_id": self.policy_id,
            "status": self.status.value,
            "designated_prop_instance_id": self.designated_prop_instance_id,
            "instruction_actor_ids": list(self.instruction_actor_ids),
            "current_custodian_id": self.current_custodian_id,
            "victim_id": self.victim_id,
            "last_sequence": self.last_sequence,
            "seen_event_ids": list(self.seen_event_ids),
            "provenance": [entry.to_dict() for entry in self.provenance],
        }

    @classmethod
    def from_dict(cls, data: object) -> "CovertObjectiveState":
        _require(isinstance(data, Mapping), "covert state must be an object")
        mapping = cast(Mapping[str, Any], data)
        expected = {"objective_id", "policy_id", "status", "designated_prop_instance_id", "instruction_actor_ids", "current_custodian_id", "victim_id", "last_sequence", "seen_event_ids", "provenance"}
        _strict_keys(mapping, expected, "covert state")
        instruction_actor_ids = _ids(
            mapping["instruction_actor_ids"], "instruction_actor_ids"
        )
        seen_event_ids = _ids(
            mapping["seen_event_ids"], "seen_event_ids", allow_empty=True
        )
        provenance_data = mapping["provenance"]
        _require(
            isinstance(provenance_data, Sequence)
            and not isinstance(provenance_data, (str, bytes)),
            "provenance must be an array",
        )
        state = cls(
            objective_id=mapping["objective_id"],
            policy_id=mapping["policy_id"],
            status=CovertStatus(mapping["status"]),
            designated_prop_instance_id=mapping["designated_prop_instance_id"],
            instruction_actor_ids=instruction_actor_ids,
            current_custodian_id=mapping["current_custodian_id"],
            victim_id=mapping["victim_id"],
            last_sequence=mapping["last_sequence"],
            seen_event_ids=seen_event_ids,
            provenance=tuple(
                PropCustodyEntry.from_dict(item) for item in provenance_data
            ),
        )
        _validate_covert_state(state)
        return state


@dataclass(frozen=True)
class CovertTransitionResult:
    private_state: CovertObjectiveState
    public_facts: Tuple[PublicWorldFact, ...] = ()
    witness_attribution: Tuple[WitnessAttribution, ...] = ()


def _roles(actor_roles: Mapping[str, ActorRole]) -> dict[str, ActorRole]:
    _require(isinstance(actor_roles, Mapping) and bool(actor_roles), "actor_roles must be a non-empty mapping")
    normalized: dict[str, ActorRole] = {}
    for actor_id, role in actor_roles.items():
        _nonempty(actor_id, "actor role id")
        try:
            normalized[actor_id] = role if isinstance(role, ActorRole) else ActorRole(role)
        except ValueError as exc:
            raise ProductionMechanicsError(f"unknown role for actor {actor_id!r}") from exc
    return normalized


def create_covert_objective(
    *, objective_id: str, designated_prop_instance_id: str,
    instruction_actor_ids: Sequence[str], actor_roles: Mapping[str, ActorRole],
    pack_id: str = "uk_s2e06_poisoned_chalice",
) -> CovertObjectiveState:
    pack = get_admitted_production_mechanics_pack(pack_id)
    _require(pack.kind is MechanicsKind.COVERT_OBJECTIVE, "pack is not covert")
    roles = _roles(actor_roles)
    actors = _ids(instruction_actor_ids, "instruction_actor_ids")
    _require(all(actor in roles for actor in actors), "unknown instruction actor")
    _require(all(roles[actor] is ActorRole.TRAITOR for actor in actors), "instruction actors must be Traitors")
    state = CovertObjectiveState(
        objective_id=_nonempty(objective_id, "objective_id"),
        policy_id=pack.pack_id,
        status=CovertStatus.INSTRUCTED,
        designated_prop_instance_id=_nonempty(designated_prop_instance_id, "designated_prop_instance_id"),
        instruction_actor_ids=actors,
    )
    _validate_covert_state(state)
    return state


def _validate_covert_state(state: CovertObjectiveState) -> None:
    _nonempty(state.objective_id, "objective_id")
    _require(state.policy_id == UK_S2E06_POISONED_CHALICE.pack_id, "covert policy mismatch")
    _require(isinstance(state.status, CovertStatus), "invalid covert status")
    _nonempty(state.designated_prop_instance_id, "designated_prop_instance_id")
    _ids(state.instruction_actor_ids, "instruction_actor_ids")
    _require(type(state.last_sequence) is int and state.last_sequence >= 0, "last_sequence invalid")
    _ids(state.seen_event_ids, "seen_event_ids", allow_empty=True)
    _require(len(state.seen_event_ids) == state.last_sequence, "event sequence history is not contiguous")
    if state.current_custodian_id is not None:
        _nonempty(state.current_custodian_id, "current_custodian_id")
    if state.status is CovertStatus.RESOLVED:
        _nonempty(state.victim_id, "resolved victim_id")
    else:
        _require(state.victim_id is None, "non-resolved state cannot have victim")
    previous: Optional[str] = None
    previous_sequence = 0
    custody_event_ids: set[str] = set()
    for entry in state.provenance:
        entry.validate()
        _require(entry.sequence <= state.last_sequence, "custody sequence exceeds objective sequence")
        _require(entry.sequence > previous_sequence, "custody sequence must be strictly increasing")
        _require(entry.event_id in state.seen_event_ids, "custody event missing from objective history")
        _require(entry.event_id not in custody_event_ids, "duplicate custody event id")
        _require(entry.prop_instance_id == state.designated_prop_instance_id, "custody wrong prop")
        _require(entry.prior_custodian_id == previous, "custody prior custodian mismatch")
        custody_event_ids.add(entry.event_id)
        previous_sequence = entry.sequence
        previous = entry.new_custodian_id
    _require(previous == state.current_custodian_id, "current custodian disagrees with provenance")


def transition_covert_objective(
    state: CovertObjectiveState,
    event: CovertEvent,
    *,
    actor_roles: Mapping[str, ActorRole],
) -> CovertTransitionResult:
    _validate_covert_state(state)
    _require(state.status not in _TERMINAL_COVERT, "covert objective is terminal")
    event.validate()
    roles = _roles(actor_roles)
    _require(event.sequence == state.last_sequence + 1, "covert event sequence gap or replay")
    _require(event.event_id not in state.seen_event_ids, "duplicate covert event_id")
    referenced = [event.actor_id, event.target_id, event.prior_custodian_id, event.new_custodian_id, *event.direct_witness_ids]
    _require(all(actor is None or actor in roles for actor in referenced), "unknown actor in covert event")

    status = state.status
    custodian = state.current_custodian_id
    victim = state.victim_id
    provenance = list(state.provenance)
    public: list[PublicWorldFact] = []
    witnesses: list[WitnessAttribution] = []
    exact_prop = event.prop_instance_id == state.designated_prop_instance_id

    if event.kind is CovertEventKind.PROP_LOCATED:
        _require(status is CovertStatus.INSTRUCTED, "prop may only be located after instruction")
        _require(exact_prop, "located wrong prop")
        _require(event.actor_id in state.instruction_actor_ids, "only instructed actor may locate prop")
        _require(event.prior_custodian_id is None and event.new_custodian_id == event.actor_id, "initial custody fields invalid")
        assert event.actor_id is not None
        provenance.append(PropCustodyEntry(event.sequence, event.event_id, event.prop_instance_id, None, event.actor_id, event.location_id))
        custodian = event.actor_id
        status = CovertStatus.PROP_LOCATED
    elif event.kind is CovertEventKind.CUSTODY_TRANSFER:
        _require(status in {CovertStatus.PROP_LOCATED, CovertStatus.PUBLIC_CIRCULATION}, "custody transfer at invalid stage")
        _require(exact_prop, "custody transfer wrong prop")
        _require(event.prior_custodian_id == custodian and event.actor_id == custodian, "wrong prior custodian")
        _require(event.new_custodian_id is not None, "new custodian required")
        assert event.new_custodian_id is not None
        provenance.append(PropCustodyEntry(event.sequence, event.event_id, event.prop_instance_id, custodian, event.new_custodian_id, event.location_id))
        custodian = event.new_custodian_id
    elif event.kind is CovertEventKind.PROP_CIRCULATED:
        _require(status in {CovertStatus.PROP_LOCATED, CovertStatus.PUBLIC_CIRCULATION}, "circulation at invalid stage")
        _require(exact_prop, "circulated wrong prop")
        _require(event.actor_id == custodian, "only current custodian may circulate prop")
        status = CovertStatus.PUBLIC_CIRCULATION
        public.append(PublicWorldFact(event.sequence, event.event_id, event.kind.value, event.actor_id, event.target_id, event.prop_instance_id, event.location_id))
    elif event.kind is CovertEventKind.LIPS_TOUCH_PROP:
        _require(status in {CovertStatus.PROP_LOCATED, CovertStatus.PUBLIC_CIRCULATION}, "lips-touch at invalid stage")
        _require(event.target_id is not None, "lips-touch target required")
        public.append(PublicWorldFact(event.sequence, event.event_id, event.kind.value, event.actor_id, event.target_id, event.prop_instance_id, event.location_id))
        witnesses.extend(
            WitnessAttribution(w, event.event_id, event.actor_id, event.target_id, event.prop_instance_id, event.location_id)
            for w in event.direct_witness_ids
        )
        if exact_prop and roles[event.target_id] is ActorRole.FAITHFUL:
            status = CovertStatus.RESOLVED
            victim = event.target_id
    elif event.kind is CovertEventKind.TASK_EXPOSED:
        status = CovertStatus.EXPOSED
        public.append(PublicWorldFact(event.sequence, event.event_id, event.kind.value, event.actor_id, None, None, event.location_id))
    elif event.kind is CovertEventKind.TASK_EXPIRED:
        status = CovertStatus.EXPIRED
    else:
        raise ProductionMechanicsError("unknown covert event")

    next_state = replace(
        state,
        status=status,
        current_custodian_id=custodian,
        victim_id=victim,
        last_sequence=event.sequence,
        seen_event_ids=state.seen_event_ids + (event.event_id,),
        provenance=tuple(provenance),
    )
    _validate_covert_state(next_state)
    return CovertTransitionResult(next_state, tuple(public), tuple(witnesses))


@dataclass(frozen=True)
class MissionEvent:
    sequence: int
    event_id: str
    kind: MissionEventKind
    map_id: str
    gate_id: Optional[str] = None
    prop_instance_id: Optional[str] = None
    actor_id: Optional[str] = None
    occupant_ids: Tuple[str, ...] = ()
    destination: Optional[str] = None

    def validate(self) -> None:
        _require(type(self.sequence) is int and self.sequence > 0, "mission event sequence must be positive")
        _nonempty(self.event_id, "mission event_id")
        _require(isinstance(self.kind, MissionEventKind), "unknown mission event kind")
        _nonempty(self.map_id, "mission map_id")
        _ids(self.occupant_ids, "occupant_ids", allow_empty=True)


@dataclass(frozen=True)
class RouteMissionState:
    mission_id: str
    policy_id: str
    stage: MissionStage
    next_gate_index: int = 0
    alarm_armed: bool = False
    removed_prop_instance_ids: Tuple[str, ...] = ()
    transport_occupant_ids: Tuple[str, ...] = ()
    transport_destination: Optional[str] = None
    last_sequence: int = 0
    seen_event_ids: Tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "policy_id": self.policy_id,
            "stage": self.stage.value,
            "next_gate_index": self.next_gate_index,
            "alarm_armed": self.alarm_armed,
            "removed_prop_instance_ids": list(self.removed_prop_instance_ids),
            "transport_occupant_ids": list(self.transport_occupant_ids),
            "transport_destination": self.transport_destination,
            "last_sequence": self.last_sequence,
            "seen_event_ids": list(self.seen_event_ids),
        }

    @classmethod
    def from_dict(cls, data: object) -> "RouteMissionState":
        _require(isinstance(data, Mapping), "mission state must be an object")
        mapping = cast(Mapping[str, Any], data)
        expected = {"mission_id", "policy_id", "stage", "next_gate_index", "alarm_armed", "removed_prop_instance_ids", "transport_occupant_ids", "transport_destination", "last_sequence", "seen_event_ids"}
        _strict_keys(mapping, expected, "mission state")
        removed_prop_ids = _ids(
            mapping["removed_prop_instance_ids"],
            "removed_prop_instance_ids",
            allow_empty=True,
        )
        occupant_ids = _ids(
            mapping["transport_occupant_ids"],
            "transport_occupant_ids",
            allow_empty=True,
        )
        seen_event_ids = _ids(
            mapping["seen_event_ids"], "seen_event_ids", allow_empty=True
        )
        state = cls(
            mission_id=mapping["mission_id"],
            policy_id=mapping["policy_id"],
            stage=MissionStage(mapping["stage"]),
            next_gate_index=mapping["next_gate_index"],
            alarm_armed=mapping["alarm_armed"],
            removed_prop_instance_ids=removed_prop_ids,
            transport_occupant_ids=occupant_ids,
            transport_destination=mapping["transport_destination"],
            last_sequence=mapping["last_sequence"],
            seen_event_ids=seen_event_ids,
        )
        _validate_mission_state(state)
        return state


def create_route_mission(
    mission_id: str,
    *, pack_id: str = "au_s2e09_route_alarm_extraction",
) -> RouteMissionState:
    pack = get_admitted_production_mechanics_pack(pack_id)
    _require(pack.kind is MechanicsKind.ROUTE_EXTRACTION_MISSION, "pack is not a route mission")
    state = RouteMissionState(
        mission_id=_nonempty(mission_id, "mission_id"),
        policy_id=pack.pack_id,
        stage=MissionStage.BRIEFED,
    )
    _validate_mission_state(state)
    return state


def _mission_policy(state: RouteMissionState) -> RouteMissionPolicy:
    pack = get_admitted_production_mechanics_pack(state.policy_id)
    _require(pack.mission is not None, "mission policy missing")
    return pack.mission


def _validate_mission_state(state: RouteMissionState) -> None:
    _nonempty(state.mission_id, "mission_id")
    policy = _mission_policy(state)
    _require(isinstance(state.stage, MissionStage), "invalid mission stage")
    _require(type(state.next_gate_index) is int and 0 <= state.next_gate_index <= len(policy.ordered_gate_ids), "next_gate_index invalid")
    _require(type(state.alarm_armed) is bool, "alarm_armed must be boolean")
    _ids(state.removed_prop_instance_ids, "removed_prop_instance_ids", allow_empty=True)
    _ids(state.transport_occupant_ids, "transport_occupant_ids", allow_empty=True)
    _ids(state.seen_event_ids, "seen_event_ids", allow_empty=True)
    _require(type(state.last_sequence) is int and state.last_sequence >= 0, "mission last_sequence invalid")
    _require(len(state.seen_event_ids) == state.last_sequence, "mission event history not contiguous")

    before_alarm = {
        MissionStage.BRIEFED,
        MissionStage.ROUTE_ACTIVE,
        MissionStage.GATED_PROGRESS,
        MissionStage.FINAL_PICKUP_AVAILABLE,
    }
    after_alarm = {
        MissionStage.ALARM_ARMED,
        MissionStage.EXTRACTION_ACTIVE,
        MissionStage.HOST_TRANSPORT,
        MissionStage.COMPLETE,
    }
    if state.stage is MissionStage.BRIEFED:
        _require(state.next_gate_index == 0, "briefed mission cannot have gate progress")
    elif state.stage is MissionStage.ROUTE_ACTIVE:
        _require(state.next_gate_index == 0, "new route cannot have gate progress")
    elif state.stage is MissionStage.GATED_PROGRESS:
        _require(0 < state.next_gate_index < len(policy.ordered_gate_ids), "gated progress index invalid")
    else:
        _require(state.next_gate_index == len(policy.ordered_gate_ids), "stage requires every route gate complete")

    if state.stage in before_alarm:
        _require(state.alarm_armed is False, "alarm cannot be armed before final pickup")
        _require(not state.removed_prop_instance_ids, "final pickup cannot be removed before alarm")
    if state.stage in after_alarm:
        _require(state.alarm_armed is True, "post-pickup stage requires armed alarm")
        _require(
            state.removed_prop_instance_ids == (policy.final_pickup_prop_instance_id,),
            "post-pickup state requires exactly the designated removed prop",
        )

    if state.stage not in {MissionStage.HOST_TRANSPORT, MissionStage.COMPLETE}:
        _require(not state.transport_occupant_ids, "transport occupants present before host transport")
        _require(state.transport_destination is None, "transport destination present before host transport")
    else:
        _require(bool(state.transport_occupant_ids), "transport occupants required")
        _require(set(state.transport_occupant_ids).issubset(policy.allowed_occupant_ids), "undeclared transport occupant")
        _require(state.transport_destination == policy.extraction_destination, "transport destination mismatch")


def transition_route_mission(state: RouteMissionState, event: MissionEvent) -> RouteMissionState:
    _validate_mission_state(state)
    _require(state.stage is not MissionStage.COMPLETE, "mission is complete")
    event.validate()
    policy = _mission_policy(state)
    _require(event.sequence == state.last_sequence + 1, "mission event sequence gap or replay")
    _require(event.event_id not in state.seen_event_ids, "duplicate mission event_id")
    _require(event.map_id == policy.map_id, "mission map mismatch")

    stage = state.stage
    gate_index = state.next_gate_index
    alarm = state.alarm_armed
    removed = state.removed_prop_instance_ids
    occupants = state.transport_occupant_ids
    destination = state.transport_destination

    if event.kind is MissionEventKind.START_ROUTE:
        _require(stage is MissionStage.BRIEFED, "route may only start after briefing")
        stage = MissionStage.ROUTE_ACTIVE
    elif event.kind is MissionEventKind.COMPLETE_GATE:
        _require(stage in {MissionStage.ROUTE_ACTIVE, MissionStage.GATED_PROGRESS}, "gate at invalid stage")
        _require(gate_index < len(policy.ordered_gate_ids), "all gates already complete")
        _require(event.gate_id == policy.ordered_gate_ids[gate_index], "wrong gate order or id")
        gate_index += 1
        stage = MissionStage.FINAL_PICKUP_AVAILABLE if gate_index == len(policy.ordered_gate_ids) else MissionStage.GATED_PROGRESS
    elif event.kind is MissionEventKind.REMOVE_FINAL_PICKUP:
        _require(stage is MissionStage.FINAL_PICKUP_AVAILABLE, "pickup not available")
        _require(event.prop_instance_id == policy.final_pickup_prop_instance_id, "wrong final pickup prop")
        _require(event.prop_instance_id not in removed, "final pickup already removed")
        removed = removed + (event.prop_instance_id,)
        alarm = True
        stage = MissionStage.ALARM_ARMED
    elif event.kind is MissionEventKind.START_EXTRACTION_FROM_ALARM:
        _require(stage is MissionStage.ALARM_ARMED and alarm, "extraction requires armed alarm")
        stage = MissionStage.EXTRACTION_ACTIVE
    elif event.kind is MissionEventKind.HOST_TRANSPORT:
        _require(stage is MissionStage.EXTRACTION_ACTIVE, "host transport requires active extraction")
        _require(event.actor_id == policy.host_actor_id, "wrong transport actor")
        event_occupants = _ids(event.occupant_ids, "occupant_ids")
        _require(set(event_occupants).issubset(policy.allowed_occupant_ids), "undeclared extraction occupant")
        _require(event.destination == policy.extraction_destination, "explicit extraction destination required")
        occupants = event_occupants
        destination = event.destination
        stage = MissionStage.HOST_TRANSPORT
    elif event.kind is MissionEventKind.COMPLETE_EXTRACTION:
        _require(stage is MissionStage.HOST_TRANSPORT, "extraction completion at invalid stage")
        _require(event.actor_id == policy.host_actor_id, "wrong host completing extraction")
        _require(event.destination == policy.extraction_destination, "completion destination mismatch")
        stage = MissionStage.COMPLETE
    else:
        raise ProductionMechanicsError("unknown mission event")

    next_state = replace(
        state,
        stage=stage,
        next_gate_index=gate_index,
        alarm_armed=alarm,
        removed_prop_instance_ids=removed,
        transport_occupant_ids=occupants,
        transport_destination=destination,
        last_sequence=event.sequence,
        seen_event_ids=state.seen_event_ids + (event.event_id,),
    )
    _validate_mission_state(next_state)
    return next_state

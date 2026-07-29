"""Pure production-mechanics packs: UK S2E6 covert objective + AU S2E9 route mission."""

from __future__ import annotations

import copy

import pytest

from src.traitorsim.core.production_mechanics import (
    ADMITTED_PRODUCTION_MECHANICS_PACKS,
    AU_S2E09_ROUTE_ALARM_EXTRACTION,
    UK_S2E06_POISONED_CHALICE,
    ActorRole,
    CovertEvent,
    CovertEventKind,
    CovertObjectiveState,
    CovertStatus,
    MechanicsKind,
    MissionEvent,
    MissionEventKind,
    MissionStage,
    ProductionMechanicsError,
    ProductionMechanicsPack,
    RouteMissionState,
    TRIGGER_FIRST_FAITHFUL_LIPS,
    admit_production_mechanics_pack,
    create_covert_objective,
    create_route_mission,
    get_admitted_production_mechanics_pack,
    transition_covert_objective,
    transition_route_mission,
)


ROLES = {
    "t1": ActorRole.TRAITOR,
    "t2": ActorRole.TRAITOR,
    "f1": ActorRole.FAITHFUL,
    "f2": ActorRole.FAITHFUL,
    "w1": ActorRole.FAITHFUL,
}
PROP = "poisoned-chalice-instance-7"


def cevent(seq, kind, *, event_id=None, actor="t1", target=None, prop=PROP,
           witnesses=(), prior=None, new=None, location="library"):
    return CovertEvent(
        sequence=seq,
        event_id=event_id or f"covert-{seq}",
        kind=kind,
        actor_id=actor,
        target_id=target,
        prop_instance_id=prop,
        location_id=location,
        direct_witness_ids=tuple(witnesses),
        prior_custodian_id=prior,
        new_custodian_id=new,
    )


def located_state():
    state = create_covert_objective(
        objective_id="objective-1",
        designated_prop_instance_id=PROP,
        instruction_actor_ids=("t1", "t2"),
        actor_roles=ROLES,
    )
    return transition_covert_objective(
        state,
        cevent(1, CovertEventKind.PROP_LOCATED, actor="t1", prior=None, new="t1"),
        actor_roles=ROLES,
    ).private_state


def mevent(seq, kind, *, event_id=None, map_id=None, gate=None, prop=None,
           actor=None, occupants=(), destination=None):
    policy = AU_S2E09_ROUTE_ALARM_EXTRACTION.mission
    assert policy is not None
    return MissionEvent(
        sequence=seq,
        event_id=event_id or f"mission-{seq}",
        kind=kind,
        map_id=map_id or policy.map_id,
        gate_id=gate,
        prop_instance_id=prop,
        actor_id=actor,
        occupant_ids=tuple(occupants),
        destination=destination,
    )


def mission_through_gates():
    policy = AU_S2E09_ROUTE_ALARM_EXTRACTION.mission
    assert policy is not None
    state = create_route_mission("mission-1")
    state = transition_route_mission(state, mevent(1, MissionEventKind.START_ROUTE))
    for seq, gate in enumerate(policy.ordered_gate_ids, start=2):
        state = transition_route_mission(
            state, mevent(seq, MissionEventKind.COMPLETE_GATE, gate=gate)
        )
    return state


def mission_alarm_armed():
    policy = AU_S2E09_ROUTE_ALARM_EXTRACTION.mission
    assert policy is not None
    state = mission_through_gates()
    return transition_route_mission(
        state,
        mevent(
            state.last_sequence + 1,
            MissionEventKind.REMOVE_FINAL_PICKUP,
            prop=policy.final_pickup_prop_instance_id,
        ),
    )


def test_admitted_pack_registry_is_exact_and_validated():
    assert UK_S2E06_POISONED_CHALICE.pack_id == "uk_s2e06_poisoned_chalice"
    assert UK_S2E06_POISONED_CHALICE.covert is not None
    assert UK_S2E06_POISONED_CHALICE.covert.trigger_predicate == TRIGGER_FIRST_FAITHFUL_LIPS
    assert AU_S2E09_ROUTE_ALARM_EXTRACTION.pack_id == "au_s2e09_route_alarm_extraction"
    assert set(ADMITTED_PRODUCTION_MECHANICS_PACKS) == {
        "uk_s2e06_poisoned_chalice",
        "au_s2e09_route_alarm_extraction",
    }
    assert get_admitted_production_mechanics_pack("uk_s2e06_poisoned_chalice") is UK_S2E06_POISONED_CHALICE
    with pytest.raises(ProductionMechanicsError, match="unknown"):
        get_admitted_production_mechanics_pack("majority_split_guess")
    with pytest.raises(ProductionMechanicsError, match="validated"):
        admit_production_mechanics_pack(
            ProductionMechanicsPack(
                pack_id="unvalidated",
                version="1.0.0",
                kind=MechanicsKind.COVERT_OBJECTIVE,
                territory="UK",
                series=2,
                episode=6,
                validated=False,
                covert=UK_S2E06_POISONED_CHALICE.covert,
            )
        )


def test_covert_creation_requires_known_traitor_instruction_actors():
    with pytest.raises(ProductionMechanicsError, match="Traitors"):
        create_covert_objective(
            objective_id="x", designated_prop_instance_id=PROP,
            instruction_actor_ids=("f1",), actor_roles=ROLES,
        )
    with pytest.raises(ProductionMechanicsError, match="unknown"):
        create_covert_objective(
            objective_id="x", designated_prop_instance_id=PROP,
            instruction_actor_ids=("missing",), actor_roles=ROLES,
        )


def test_exact_first_faithful_lips_trigger_and_non_triggers():
    state = located_state()
    # Generic public circulation is a visible world fact, not a resolution.
    result = transition_covert_objective(
        state, cevent(2, CovertEventKind.PROP_CIRCULATED, actor="t1", target="f1"),
        actor_roles=ROLES,
    )
    state = result.private_state
    assert state.status is CovertStatus.PUBLIC_CIRCULATION
    assert state.victim_id is None
    assert len(result.public_facts) == 1

    # A Faithful touching another chalice does not trigger.
    result = transition_covert_objective(
        state,
        cevent(3, CovertEventKind.LIPS_TOUCH_PROP, actor="t1", target="f1", prop="ordinary-cup"),
        actor_roles=ROLES,
    )
    state = result.private_state
    assert state.status is CovertStatus.PUBLIC_CIRCULATION
    assert state.victim_id is None

    # A Traitor touching the designated chalice does not trigger.
    result = transition_covert_objective(
        state,
        cevent(4, CovertEventKind.LIPS_TOUCH_PROP, actor="t2", target="t2", witnesses=("w1",)),
        actor_roles=ROLES,
    )
    state = result.private_state
    assert state.status is CovertStatus.PUBLIC_CIRCULATION
    assert state.victim_id is None
    assert [item.witness_id for item in result.witness_attribution] == ["w1"]

    # First exact Faithful lips-touch resolves exactly once.
    result = transition_covert_objective(
        state,
        cevent(5, CovertEventKind.LIPS_TOUCH_PROP, actor="t1", target="f2", witnesses=("w1", "f1")),
        actor_roles=ROLES,
    )
    state = result.private_state
    assert state.status is CovertStatus.RESOLVED
    assert state.victim_id == "f2"
    assert [item.witness_id for item in result.witness_attribution] == ["w1", "f1"]
    assert set(result.public_facts[0].to_dict()).isdisjoint({"role", "victim_role", "traitor_ids"})
    with pytest.raises(ProductionMechanicsError, match="terminal"):
        transition_covert_objective(
            state, cevent(6, CovertEventKind.LIPS_TOUCH_PROP, target="f1"), actor_roles=ROLES
        )


def test_prop_provenance_chain_is_exact_append_only_and_round_trips():
    state = located_state()
    state = transition_covert_objective(
        state,
        cevent(2, CovertEventKind.CUSTODY_TRANSFER, actor="t1", prior="t1", new="f1"),
        actor_roles=ROLES,
    ).private_state
    assert state.current_custodian_id == "f1"
    assert [entry.new_custodian_id for entry in state.provenance] == ["t1", "f1"]
    restored = CovertObjectiveState.from_dict(copy.deepcopy(state.to_dict()))
    assert restored == state
    exported = state.to_dict()
    exported["provenance"][0]["new_custodian_id"] = "mutated"
    assert state.provenance[0].new_custodian_id == "t1"

    with pytest.raises(ProductionMechanicsError, match="prior custodian"):
        transition_covert_objective(
            state,
            cevent(3, CovertEventKind.CUSTODY_TRANSFER, actor="t1", prior="t1", new="f2"),
            actor_roles=ROLES,
        )
    with pytest.raises(ProductionMechanicsError, match="wrong prop"):
        transition_covert_objective(
            state,
            cevent(3, CovertEventKind.CUSTODY_TRANSFER, actor="f1", prior="f1", new="f2", prop="copy"),
            actor_roles=ROLES,
        )
    with pytest.raises(ProductionMechanicsError, match="sequence"):
        transition_covert_objective(
            state,
            cevent(2, CovertEventKind.CUSTODY_TRANSFER, actor="f1", prior="f1", new="f2", event_id="covert-2b"),
            actor_roles=ROLES,
        )
    with pytest.raises(ProductionMechanicsError, match="unknown actor"):
        transition_covert_objective(
            state,
            cevent(3, CovertEventKind.LIPS_TOUCH_PROP, target="ghost"),
            actor_roles=ROLES,
        )


def test_exposed_and_expired_states_are_terminal():
    for kind, expected in (
        (CovertEventKind.TASK_EXPOSED, CovertStatus.EXPOSED),
        (CovertEventKind.TASK_EXPIRED, CovertStatus.EXPIRED),
    ):
        state = located_state()
        state = transition_covert_objective(
            state, cevent(2, kind), actor_roles=ROLES
        ).private_state
        assert state.status is expected
        with pytest.raises(ProductionMechanicsError, match="terminal"):
            transition_covert_objective(
                state, cevent(3, CovertEventKind.PROP_CIRCULATED), actor_roles=ROLES
            )


def test_route_mission_happy_path_and_json_round_trip():
    policy = AU_S2E09_ROUTE_ALARM_EXTRACTION.mission
    assert policy is not None
    state = mission_through_gates()
    assert state.stage is MissionStage.FINAL_PICKUP_AVAILABLE
    assert state.next_gate_index == len(policy.ordered_gate_ids)

    state = transition_route_mission(
        state,
        mevent(state.last_sequence + 1, MissionEventKind.REMOVE_FINAL_PICKUP,
               prop=policy.final_pickup_prop_instance_id),
    )
    assert state.stage is MissionStage.ALARM_ARMED and state.alarm_armed
    assert policy.final_pickup_prop_instance_id in state.removed_prop_instance_ids

    state = transition_route_mission(
        state, mevent(state.last_sequence + 1, MissionEventKind.START_EXTRACTION_FROM_ALARM)
    )
    assert state.stage is MissionStage.EXTRACTION_ACTIVE

    state = transition_route_mission(
        state,
        mevent(state.last_sequence + 1, MissionEventKind.HOST_TRANSPORT,
               actor=policy.host_actor_id, occupants=("team_a", "team_c"),
               destination=policy.extraction_destination),
    )
    assert state.stage is MissionStage.HOST_TRANSPORT
    assert state.transport_occupant_ids == ("team_a", "team_c")

    state = transition_route_mission(
        state,
        mevent(state.last_sequence + 1, MissionEventKind.COMPLETE_EXTRACTION,
               actor=policy.host_actor_id, destination=policy.extraction_destination),
    )
    assert state.stage is MissionStage.COMPLETE
    assert RouteMissionState.from_dict(copy.deepcopy(state.to_dict())) == state
    with pytest.raises(ProductionMechanicsError, match="complete"):
        transition_route_mission(
            state,
            mevent(state.last_sequence + 1, MissionEventKind.COMPLETE_EXTRACTION,
                   actor=policy.host_actor_id, destination=policy.extraction_destination),
        )


def test_route_and_gate_transitions_fail_closed():
    policy = AU_S2E09_ROUTE_ALARM_EXTRACTION.mission
    assert policy is not None
    state = create_route_mission("mission-x")
    with pytest.raises(ProductionMechanicsError, match="map"):
        transition_route_mission(state, mevent(1, MissionEventKind.START_ROUTE, map_id="wrong"))
    with pytest.raises(ProductionMechanicsError, match="gate"):
        transition_route_mission(state, mevent(1, MissionEventKind.COMPLETE_GATE, gate=policy.ordered_gate_ids[0]))

    state = transition_route_mission(state, mevent(1, MissionEventKind.START_ROUTE))
    with pytest.raises(ProductionMechanicsError, match="wrong gate"):
        transition_route_mission(state, mevent(2, MissionEventKind.COMPLETE_GATE, gate=policy.ordered_gate_ids[1]))
    with pytest.raises(ProductionMechanicsError, match="sequence"):
        transition_route_mission(state, mevent(3, MissionEventKind.COMPLETE_GATE, gate=policy.ordered_gate_ids[0]))


def test_pickup_alarm_extraction_and_transport_fail_closed():
    policy = AU_S2E09_ROUTE_ALARM_EXTRACTION.mission
    assert policy is not None
    ready = mission_through_gates()
    with pytest.raises(ProductionMechanicsError, match="wrong final pickup"):
        transition_route_mission(
            ready,
            mevent(ready.last_sequence + 1, MissionEventKind.REMOVE_FINAL_PICKUP, prop="wrong"),
        )
    with pytest.raises(ProductionMechanicsError, match="armed alarm"):
        transition_route_mission(
            ready,
            mevent(ready.last_sequence + 1, MissionEventKind.START_EXTRACTION_FROM_ALARM),
        )

    alarm = mission_alarm_armed()
    with pytest.raises(ProductionMechanicsError, match="active extraction"):
        transition_route_mission(
            alarm,
            mevent(alarm.last_sequence + 1, MissionEventKind.HOST_TRANSPORT,
                   actor=policy.host_actor_id, occupants=("team_a",),
                   destination=policy.extraction_destination),
        )
    extraction = transition_route_mission(
        alarm, mevent(alarm.last_sequence + 1, MissionEventKind.START_EXTRACTION_FROM_ALARM)
    )
    for kwargs, match in (
        ({"actor": "contestant", "occupants": ("team_a",), "destination": policy.extraction_destination}, "transport actor"),
        ({"actor": policy.host_actor_id, "occupants": ("intruder",), "destination": policy.extraction_destination}, "undeclared"),
        ({"actor": policy.host_actor_id, "occupants": ("team_a",), "destination": None}, "destination"),
    ):
        with pytest.raises(ProductionMechanicsError, match=match):
            transition_route_mission(
                extraction,
                mevent(extraction.last_sequence + 1, MissionEventKind.HOST_TRANSPORT, **kwargs),
            )


def test_unknown_timer_event_and_malformed_state_fail_closed():
    state = create_route_mission("mission-y")
    policy = AU_S2E09_ROUTE_ALARM_EXTRACTION.mission
    assert policy is not None
    bad_event = MissionEvent(
        sequence=1,
        event_id="timer",
        kind="timer_elapsed",  # type: ignore[arg-type]
        map_id=policy.map_id,
    )
    with pytest.raises(ProductionMechanicsError, match="unknown"):
        transition_route_mission(state, bad_event)

    malformed = state.to_dict()
    malformed["extra"] = True
    with pytest.raises(ProductionMechanicsError, match="fields mismatch"):
        RouteMissionState.from_dict(malformed)

    impossible = state.to_dict()
    impossible.update({"stage": MissionStage.ALARM_ARMED.value, "alarm_armed": False})
    with pytest.raises(ProductionMechanicsError):
        RouteMissionState.from_dict(impossible)

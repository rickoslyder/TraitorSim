"""Gate C1 deterministic replay and private projection contract tests."""

import hashlib
import json
import math
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_state import (
    GameState,
    Player,
    SeerDirective,
    SeerDirectiveStatus,
    ShieldGrant,
    ShieldGrantStatus,
    ShieldVisibility,
)
from src.traitorsim.events import EventBus, EventType
from src.traitorsim.events.projection import build_world_projection_v2
from src.traitorsim.events.replay import (
    ReplayIntegrityError,
    ReplayValidationError,
    capture_knowledge_snapshot,
    canonical_json,
    make_record,
    project_replay,
)

SESSION = "game_c1_fixed"


def state() -> GameState:
    value = GameState(day=3, phase=GamePhase.MISSION, prize_pot=1234.5)
    value.players = [
        Player("p1", "Alice", Role.TRAITOR),
        Player("p2", "Bob", Role.TRAITOR),
        Player("p3", "Cara", Role.FAITHFUL),
        Player("p4", "Dan", Role.FAITHFUL),
    ]
    value.publicly_revealed_role_ids = {"p4"}
    value.players[3].alive = False
    directive = SeerDirective("seer-day-002", 2)
    directive.status = SeerDirectiveStatus.RESOLVED
    directive.candidate_id = "p3"
    directive.selected_target_id = "p1"
    directive.private_reveal_result = "traitor"
    value.seer_directives = [directive]
    value.seer_private_knowledge = {
        "p3": [
            {
                "directive_id": "seer-day-002",
                "target_player_id": "p1",
                "role": "traitor",
            }
        ]
    }
    value.shield_grants = [
        ShieldGrant(
            "g1", "p1", 3, 4, ShieldVisibility.PRIVATE, ShieldGrantStatus.PENDING
        ),
        ShieldGrant(
            "g2", "p3", 3, 4, ShieldVisibility.PUBLIC, ShieldGrantStatus.PENDING
        ),
    ]
    return value


def emit_fixture(root: Path) -> EventBus:
    bus = EventBus(SESSION, root)
    snapshot = capture_knowledge_snapshot(state())
    bus.emit(
        EventType.SESSION_STARTED,
        3,
        "mission",
        {
            "players": [{"id": p.id, "name": p.name} for p in state().players],
            "total_players": 4,
            "num_traitors": 2,
            "rule_set": "uk_s3",
        },
        knowledge=snapshot,
        overlays={
            "contestant": {"p3": {"private_note": "holder-only"}},
            "traitor_team": {"team_note": "team-only"},
            "audience": {"audience_note": "audience-only"},
        },
    )
    bus.emit(
        EventType.PHASE_CHANGED,
        3,
        "social",
        {"phase": "social"},
        knowledge=snapshot,
    )
    return bus


def test_red_contract_imports_exist():
    assert ReplayIntegrityError is not None


def test_canonical_log_is_byte_identical_and_hash_chained(tmp_path):
    one = emit_fixture(tmp_path / "one")
    two = emit_fixture(tmp_path / "two")
    assert one.canonical_path.read_bytes() == two.canonical_path.read_bytes()
    records = one.read_canonical()
    assert [record["hash"] for record in records] == [
        "24022c828812210d77c3d0e490d4de08b2f759425bb7f4cd110858d15c8044d1",
        "403cf3bff3b7ce28b8395224e017240c8e76bd8bf7e51a617945582653b6d27b",
    ]
    assert hashlib.sha256(one.canonical_path.read_bytes()).hexdigest() == (
        "05aaa94fc0272138522300262b8fcf83a8bb37f2c192c32d471a252c70d00141"
    )
    projected_hashes = {
        "public": "b79ca1d10b145ab37657a52caf663b29fd1f83c15fda5798dc7c01006041328a",
        "contestant": "550eb64d5947e91fe0ef84874185360f83d729ce80dd44b17141aeff65962811",
        "audience": "c529f5ef236ace76cdda5d7db4ec624261bf8819039829cafaa248b67e2fbdbf",
    }
    for mode, viewer_id in (
        ("public", None),
        ("contestant", "p3"),
        ("audience", "p4"),
    ):
        one_stream = canonical_json(
            project_replay(one.read_canonical(), mode=mode, viewer_id=viewer_id)
        )
        assert one_stream == canonical_json(
            project_replay(two.read_canonical(), mode=mode, viewer_id=viewer_id)
        )
        assert hashlib.sha256(one_stream).hexdigest() == projected_hashes[mode]
    assert [record["sequence"] for record in records] == [1, 2]
    assert records[0]["previous_hash"] == "0" * 64
    assert records[1]["previous_hash"] == records[0]["hash"]
    assert records[0]["event_id"] == hashlib.sha256(f"{SESSION}:1".encode()).hexdigest()
    assert "timestamp" not in one.canonical_path.read_text()
    assert oct(one.canonical_path.stat().st_mode & 0o777) == "0o600"


def test_sequence_resumes_only_after_full_validation(tmp_path):
    bus = emit_fixture(tmp_path)
    reopened = EventBus(SESSION, tmp_path)
    reopened.emit(
        EventType.DAY_STARTED,
        4,
        "breakfast",
        {"day": 4},
        knowledge=capture_knowledge_snapshot(state()),
    )
    assert [item["sequence"] for item in reopened.read_canonical()] == [1, 2, 3]
    lines = bus.canonical_path.read_text().splitlines()
    corrupt = json.loads(lines[0])
    corrupt["public_payload"]["players"][0]["name"] = "Tampered"
    lines[0] = json.dumps(corrupt, sort_keys=True, separators=(",", ":"))
    bus.canonical_path.write_text("\n".join(lines) + "\n")
    with pytest.raises(ReplayIntegrityError):
        EventBus(SESSION, tmp_path)


@pytest.mark.parametrize("content", ["{bad\n", "\n"])
def test_malformed_or_blank_canonical_fails_closed(tmp_path, content):
    bus = emit_fixture(tmp_path)
    bus.canonical_path.write_text(content)
    with pytest.raises(ReplayIntegrityError):
        EventBus(SESSION, tmp_path)


def test_public_files_have_no_secret_canaries(tmp_path):
    bus = emit_fixture(tmp_path)
    host = state()
    bus.write_host_snapshot(host)
    bus.write_snapshot_v1_public(host)
    public = bus.events_path.read_text() + bus.snapshot_path.read_text()
    for canary in ["holder-only", "team-only", "audience-only", '"role":"traitor"']:
        assert canary not in public
    assert oct(bus.host_snapshot_path.stat().st_mode & 0o777) == "0o600"


def test_historical_projection_knowledge_matrix_and_future_non_leak(tmp_path):
    bus = emit_fixture(tmp_path)
    historical = bus.read_canonical()
    later = state()
    later.players[2].role = Role.TRAITOR
    later.seer_private_knowledge["p1"] = [{"target_player_id": "p3", "role": "traitor"}]

    public = project_replay(historical, mode="public")
    assert all(
        p.get("role_visible") is None for p in public[0]["knowledge"]["roster"][:3]
    )
    assert public[0]["knowledge"]["roster"][3]["role_visible"] == "faithful"
    assert "living_traitor_team" not in public[0]["knowledge"]
    assert "private_note" not in public[0]["payload"]

    contestant = project_replay(historical, mode="contestant", viewer_id="p3")
    roles = {
        p["id"]: p.get("role_visible") for p in contestant[0]["knowledge"]["roster"]
    }
    assert roles["p3"] == "faithful" and roles["p1"] is None
    assert contestant[0]["knowledge"]["seer_knowledge"][0]["target_id"] == "p1"
    assert contestant[0]["payload"]["private_note"] == "holder-only"
    assert "p1" not in contestant[0]["knowledge"].get("living_traitor_team", [])

    team = project_replay(historical, mode="traitor_team", viewer_id="p1")
    assert team[0]["knowledge"]["living_traitor_team"] == ["p1", "p2"]
    assert team[0]["payload"]["team_note"] == "team-only"
    assert "seer_knowledge" not in team[0]["knowledge"]
    with pytest.raises(ReplayValidationError):
        project_replay(historical, mode="traitor_team", viewer_id="p3")

    audience = project_replay(historical, mode="audience", viewer_id="p4")
    assert all(p["role_visible"] for p in audience[0]["knowledge"]["roster"])
    assert audience[0]["payload"]["audience_note"] == "audience-only"
    assert "seer_knowledge_by_holder" in audience[0]["knowledge"]


def test_overlay_and_json_bounds_fail_closed(tmp_path):
    bus = EventBus(SESSION, tmp_path)
    knowledge = capture_knowledge_snapshot(state())
    with pytest.raises(ReplayValidationError):
        bus.emit(
            EventType.DAY_STARTED,
            1,
            "breakfast",
            {},
            knowledge=knowledge,
            overlays={"admin": {}},
        )
    with pytest.raises(ReplayValidationError):
        bus.emit(
            EventType.DAY_STARTED,
            1,
            "breakfast",
            {},
            knowledge=knowledge,
            overlays={"audience": {"sequence": 99}},
        )
    with pytest.raises(ReplayValidationError):
        bus.emit(
            EventType.DAY_STARTED, 1, "breakfast", {"x": math.inf}, knowledge=knowledge
        )
    with pytest.raises(ReplayValidationError):
        bus.emit(
            EventType.DAY_STARTED,
            1,
            "breakfast",
            {"seer_private_knowledge": "secret-canary"},
            knowledge=knowledge,
        )
    with pytest.raises(ReplayValidationError):
        bus.emit(
            EventType.DAY_STARTED,
            1,
            "breakfast",
            {"player_id": "p1", "role": "traitor"},
            knowledge=knowledge,
        )
    for payload in (
        {"password": "canary"},
        {"day": 1, "nested": {"Access_Token": "canary2"}},
    ):
        with pytest.raises(ReplayValidationError):
            bus.emit(
                EventType.DAY_STARTED, 1, "breakfast", payload, knowledge=knowledge
            )
    with pytest.raises(ReplayValidationError):
        bus.emit(
            EventType.DAY_STARTED,
            1,
            "breakfast",
            {"day": 1},
            knowledge=knowledge,
            overlays={"audience": {"nested": {"HASH": "collision"}}},
        )
    assert not bus.events_path.exists()


def test_world_v2_modes_and_multi_holder_shields(tmp_path):
    bus = EventBus(SESSION, tmp_path)
    host = state()
    bus.write_host_snapshot(host)
    public = build_world_projection_v2(SESSION, mode="public", sessions_dir=tmp_path)
    assert public.schema_version == "v2"
    assert sum(bool(player.shields) for player in public.players) == 1
    contestant = build_world_projection_v2(
        SESSION, mode="contestant", viewer_id="p1", sessions_dir=tmp_path
    )
    assert {p.id for p in contestant.players if p.shields} == {"p1", "p3"}
    team = build_world_projection_v2(
        SESSION, mode="traitor_team", viewer_id="p1", sessions_dir=tmp_path
    )
    assert {p.id for p in team.players if p.role_visible == "traitor"} == {"p1", "p2"}
    audience = build_world_projection_v2(
        SESSION, mode="audience", viewer_id="p4", sessions_dir=tmp_path
    )
    assert next(p for p in audience.players if p.id == "p3").seer_knowledge == [
        {"day": 2, "role": "traitor", "target_id": "p1"}
    ]
    with pytest.raises(ReplayValidationError):
        build_world_projection_v2(
            SESSION, mode="traitor_team", viewer_id="p3", sessions_dir=tmp_path
        )
    with pytest.raises(ReplayValidationError):
        build_world_projection_v2(SESSION, mode="contestant", sessions_dir=tmp_path)
    with pytest.raises(ReplayIntegrityError):
        build_world_projection_v2(
            "missing", mode="audience", viewer_id="p1", sessions_dir=tmp_path
        )


def test_public_v2_falls_back_when_host_is_absent_or_malformed(tmp_path):
    bus = EventBus(SESSION, tmp_path)
    host = state()
    bus.write_snapshot_v1_public(host)
    public = build_world_projection_v2(SESSION, mode="public", sessions_dir=tmp_path)
    assert public.day == 3 and all(not player.shields for player in public.players)
    bus.host_snapshot_path.write_text('{"phase":"garbage"}')
    bus.host_snapshot_path.chmod(0o600)
    assert (
        build_world_projection_v2(
            SESSION, mode="public", sessions_dir=tmp_path
        ).phase.value
        == "mission"
    )
    with pytest.raises(ReplayIntegrityError):
        build_world_projection_v2(
            SESSION, mode="audience", viewer_id="p1", sessions_dir=tmp_path
        )


def test_private_paths_reject_symlinks(tmp_path):
    bus = EventBus(SESSION, tmp_path)
    target = tmp_path / "target"
    target.write_text("sentinel")
    bus.canonical_path.symlink_to(target)
    with pytest.raises((OSError, ReplayIntegrityError)):
        bus.emit(
            EventType.DAY_STARTED,
            1,
            "breakfast",
            {"day": 1},
            knowledge=capture_knowledge_snapshot(state()),
        )
    assert target.read_text() == "sentinel"


def test_public_event_never_precedes_canonical_on_public_write_failure(
    tmp_path, monkeypatch
):
    bus = EventBus(SESSION, tmp_path)
    original = os.write
    calls = 0

    def fail_second(fd, data):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("sentinel write failure")
        return original(fd, data)

    monkeypatch.setattr(os, "write", fail_second)
    with pytest.raises(OSError):
        bus.emit(
            EventType.DAY_STARTED,
            1,
            "breakfast",
            {},
            knowledge=capture_knowledge_snapshot(state()),
        )
    assert bus.canonical_path.exists()
    assert not bus.events_path.exists() or not bus.events_path.read_text()
    recovered = EventBus(SESSION, tmp_path)
    assert [record["sequence"] for record in recovered.read_canonical()] == [1]


def test_authoritative_emit_writes_both_snapshots_and_is_outcome_neutral(tmp_path):
    from src.traitorsim.core.game_engine_async import GameEngineAsync

    engine = GameEngineAsync.__new__(GameEngineAsync)
    engine.game_state = state()
    engine.event_bus = EventBus(SESSION, tmp_path)
    warnings = []
    engine.logger = SimpleNamespace(warning=warnings.append)
    engine._emit_event(EventType.DAY_STARTED, {"day": 3})
    assert engine.event_bus.snapshot_path.is_file()
    assert engine.event_bus.host_snapshot_path.is_file()
    assert engine.event_bus.read_canonical()[0]["knowledge"]["roster"][0]["role"] == (
        "traitor"
    )
    engine.game_state.phase = GamePhase.SOCIAL
    engine._emit_event(EventType.PHASE_CHANGED, {"phase": "social"})
    records = engine.event_bus.read_canonical()
    assert [record["sequence"] for record in records] == [1, 2]
    public = project_replay(records, mode="public")
    holder = project_replay(records, mode="contestant", viewer_id="p3")
    audience = project_replay(records, mode="audience", viewer_id="p4")
    assert "seer_knowledge" not in public[-1]["knowledge"]
    expected = [{"day": 2, "role": "traitor", "target_id": "p1"}]
    assert holder[-1]["knowledge"]["seer_knowledge"] == expected
    assert audience[-1]["knowledge"]["seer_knowledge_by_holder"]["p3"] == expected

    before = engine.game_state
    engine.event_bus.emit = lambda *args, **kwargs: (_ for _ in ()).throw(
        OSError("sentinel I/O failure")
    )
    engine._emit_event(EventType.DAY_STARTED, {"day": 3})
    assert engine.game_state is before
    assert len(warnings) == 1
    assert "sentinel I/O failure" in warnings[0]


def semantic_state() -> GameState:
    value = GameState(day=2, phase=GamePhase.FINAL_FIREPIT, prize_pot=100.0)
    value.players = [
        Player("p1", "Alice", Role.FAITHFUL),
        Player("p2", "Bob", Role.TRAITOR),
        Player("p3", "Cara", Role.FAITHFUL),
    ]
    return value


def test_valid_production_shape_semantics_are_accepted(tmp_path):
    host = semantic_state()
    knowledge = capture_knowledge_snapshot(host)
    valid = [
        (
            EventType.SESSION_STARTED,
            "initialization",
            {
                "players": [
                    {"id": "p1", "name": "Alice"},
                    {"id": "p2", "name": "Bob"},
                    {"id": "p3", "name": "Cara"},
                ],
                "total_players": 3,
                "num_traitors": 1,
                "rule_set": "uk_s3",
            },
        ),
        (EventType.DAY_STARTED, "final_firepit", {"day": 2}),
        (EventType.PHASE_CHANGED, "final_firepit", {"phase": "final_firepit"}),
        (
            EventType.FINALE_STARTED,
            "final_firepit",
            {"entry_day": 2, "initial_roster_ids": ["p1", "p2", "p3"]},
        ),
        (
            EventType.FINALE_DECISION_ROUND_PUBLISHED,
            "final_firepit",
            {
                "decision_round": {
                    "day": 2,
                    "finale_round": 1,
                    "stable_round_id": "finale-day-2-round-1-decision",
                    "eligible_voter_ids": ["p1", "p2", "p3"],
                    "allowed_options": ["end", "banish"],
                    "decisions": [
                        {
                            "voter_id": pid,
                            "voter_name": name,
                            "decision": "banish",
                            "explanation": "Banish.",
                        }
                        for pid, name in (
                            ("p1", "Alice"),
                            ("p2", "Bob"),
                            ("p3", "Cara"),
                        )
                    ],
                }
            },
        ),
        (
            EventType.FINALE_BALLOT_ROUND_PUBLISHED,
            "final_firepit",
            {
                "ballot_round": {
                    "day": 2,
                    "finale_round": 1,
                    "subround": "runoff",
                    "stable_round_id": "finale-day-2-round-1-runoff",
                    "eligible_voter_ids": ["p3"],
                    "eligible_target_ids": ["p1", "p2"],
                    "ballots": [
                        {
                            "sequence_index": 1,
                            "voter_id": "p3",
                            "voter_name": "Cara",
                            "target_id": "p1",
                            "target_name": "Alice",
                            "explanation": "Alice.",
                        }
                    ],
                    "tally": {"p1": 1},
                    "highest_tied_ids": ["p1"],
                    "draw": None,
                }
            },
        ),
    ]
    for index, (kind, phase, payload) in enumerate(valid):
        EventBus(f"valid_{index}", tmp_path).emit(
            kind, 2, phase, payload, knowledge=knowledge
        )


@pytest.mark.parametrize(
    ("kind", "phase", "payload"),
    [
        (EventType.DAY_STARTED, "mission", {"day": 9}),
        (EventType.PHASE_CHANGED, "mission", {"phase": "social"}),
        (
            EventType.SESSION_STARTED,
            "initialization",
            {
                "players": [
                    {"id": "p1", "name": "Wrong"},
                    {"id": "p2", "name": "Bob"},
                    {"id": "p3", "name": "Cara"},
                ],
                "total_players": 3,
                "num_traitors": 1,
                "rule_set": "uk_s3",
            },
        ),
        (
            EventType.SESSION_STARTED,
            "initialization",
            {
                "players": [
                    {"id": "p1", "name": "Alice"},
                    {"id": "p2", "name": "Bob"},
                    {"id": "p3", "name": "Cara"},
                ],
                "total_players": 2,
                "num_traitors": 1,
                "rule_set": "uk_s3",
            },
        ),
        (
            EventType.SESSION_STARTED,
            "initialization",
            {
                "players": [
                    {"id": "p1", "name": "Alice"},
                    {"id": "p2", "name": "Bob"},
                    {"id": "p3", "name": "Cara"},
                ],
                "total_players": 3,
                "num_traitors": 2,
                "rule_set": "uk_s3",
            },
        ),
        (
            EventType.GAME_ENDED,
            "ended",
            {
                "winner": "faithful",
                "survivors": ["Alice", "Bob", "Cara"],
                "prize_pot": 100.0,
            },
        ),
        (
            EventType.GAME_ENDED,
            "ended",
            {"winner": "traitor", "survivors": ["Nobody"], "prize_pot": 100.0},
        ),
        (
            EventType.FINALE_STARTED,
            "final_firepit",
            {"entry_day": 2, "initial_roster_ids": ["p1", "p2"]},
        ),
        (
            EventType.FINALE_STARTED,
            "final_firepit",
            {"entry_day": 8, "initial_roster_ids": ["p1", "p2", "p3"]},
        ),
        (
            EventType.FINALE_ENDED,
            "final_firepit",
            {"terminal_condition": "unanimous_end", "winner": "faithful"},
        ),
    ],
)
def test_envelope_roster_winner_and_finale_mismatches_rejected(
    tmp_path, kind, phase, payload
):
    with pytest.raises(ReplayValidationError):
        EventBus("bad", tmp_path).emit(
            kind,
            2,
            phase,
            payload,
            knowledge=capture_knowledge_snapshot(semantic_state()),
        )


@pytest.mark.parametrize(
    "kind",
    [EventType.PLAYER_BANISHED, EventType.PLAYER_MURDERED, EventType.FINALIST_BANISHED],
)
def test_elimination_names_and_liveness_are_authoritative(tmp_path, kind):
    host = semantic_state()
    host.players[0].alive = False
    host.publicly_revealed_role_ids = {"p1"}
    payload = {"player_id": "p1", "player_name": "Wrong", "role_revealed": False}
    if kind is EventType.PLAYER_MURDERED:
        payload.pop("role_revealed")
    elif kind is EventType.PLAYER_BANISHED:
        payload.update(role_revealed=True, role="traitor")
    with pytest.raises(ReplayValidationError):
        EventBus(f"bad_{kind.value}", tmp_path).emit(
            kind,
            2,
            "final_firepit",
            payload,
            knowledge=capture_knowledge_snapshot(host),
        )

    payload["player_name"] = "Alice"
    if kind is EventType.PLAYER_BANISHED:
        payload["role"] = "faithful"
    EventBus(f"good_{kind.value}", tmp_path).emit(
        kind, 2, "final_firepit", payload, knowledge=capture_knowledge_snapshot(host)
    )


def test_unknown_phase_event_type_and_finale_eligibility_fail_closed(tmp_path):
    knowledge = capture_knowledge_snapshot(semantic_state())
    common = dict(
        session_id="closed",
        sequence=1,
        day=2,
        ordinal=1,
        public_payload={},
        overlays=None,
        knowledge=knowledge,
        previous_hash="0" * 64,
    )
    with pytest.raises(ReplayValidationError):
        make_record(phase="unknown", event_type="day_started", **common)
    with pytest.raises(ReplayValidationError):
        make_record(phase="mission", event_type="invented", **common)
    bad_decision = {
        "decision_round": {
            "day": 2,
            "finale_round": 1,
            "stable_round_id": "x",
            "eligible_voter_ids": ["p1", "p2"],
            "allowed_options": ["end", "banish"],
            "decisions": [],
        }
    }
    with pytest.raises(ReplayValidationError):
        EventBus("bad_finale", tmp_path).emit(
            EventType.FINALE_DECISION_ROUND_PUBLISHED,
            2,
            "final_firepit",
            bad_decision,
            knowledge=knowledge,
        )

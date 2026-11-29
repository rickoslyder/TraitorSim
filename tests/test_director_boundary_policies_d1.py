"""D1: late-game crash fix, host-only audit export, director boundary policies.

Every director boundary a profile enables now fires in a real
``python -m traitorsim --ruleset X`` run, through a bounded host-only
default policy (see docs/rulesets.md "Director boundary policies (D1)").
Deterministic scripted agents; no provider is ever called.
"""

from __future__ import annotations

import asyncio
import json
import stat

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import FinaleStatus, SeerDirectiveStatus
from src.traitorsim.core.rulesets import resolve_ruleset
from src.traitorsim.events import EventBus
from src.traitorsim.events.replay import project_knowledge
from tests.test_ie_s2_runnable_p4b import QuietGM, _state
from tests.test_us_s5_accomplice_and_pardon_p4f import NBAgent

PROFILES = ("uk_s3", "uk_s4", "uk_celebrity_s2", "ie_s2", "us_s5_new_blood")
ROSTER = {"uk_s3": (22, 3), "uk_s4": (22, 4), "uk_celebrity_s2": (21, 2), "ie_s2": (23, 3), "us_s5_new_blood": (22, 2)}
# Host-only vocabulary that must never reach a public artifact.
SECRETS = ("director_policy", "nominat", "host_audit", "provenance", "recruit_target", "pardon_record")


def _forbid_backends(monkeypatch):
    import src.traitorsim.core.game_engine_async as engine_module

    def forbidden(*a, **k):
        raise AssertionError("no provider/agent backend may be created")

    monkeypatch.setattr(engine_module, "create_player_backend", forbidden)


def _full_engine(ruleset_id, tmp_path, monkeypatch, *, vote_policy=None, agent_kwargs=None, **config):
    _forbid_backends(monkeypatch)
    count, traitors = ROSTER[ruleset_id]
    cfg = GameConfig.from_ruleset(
        ruleset_id, voice_mode="disabled", max_days=config.pop("max_days", 25), enable_shields=False, **config
    )
    bus = EventBus(session_id=f"d1_{ruleset_id}", base_dir=tmp_path / "sessions")
    engine = GameEngineAsync(cfg, event_bus=bus)
    state = _state(count=count, traitors=traitors, day=1)
    engine.game_state = state
    engine.gm = QuietGM()
    agent_kwargs = agent_kwargs or (lambda p: {})

    def default_policy(voter, ballot):
        # Banish Faithfuls by highest ID: no Traitor falls, no R3 offer.
        allowed = ballot["allowed_target_ids"]
        faithful = [pid for pid in allowed if state.get_player(pid).role is Role.FAITHFUL]
        return max(faithful or allowed)

    engine.player_agents = {
        p.id: NBAgent(p, vote_policy=vote_policy or default_policy, **agent_kwargs(p)) for p in state.players
    }
    return engine, state, bus


def _policies(state, name):
    return [r for r in state.director_policy_history if r["policy"] == name]


def _assert_audit_and_no_leaks(bus, state, hidden_ids=()):
    session_dir = bus.session_dir
    audit_path = session_dir / "host_audit.json"
    assert audit_path.is_file()
    assert stat.S_IMODE(audit_path.stat().st_mode) == 0o600
    audit = json.loads(audit_path.read_text())
    assert audit["visibility"] == "host_only"
    assert audit["director_policy_history"] == json.loads(json.dumps(state.director_policy_history))
    for key in ("recruitment_directives", "recruitment_history", "pardon_record", "seer_directives",
                "secret_traitor_record", "director_recruitment_policy_history", "murder_decision_history"):
        assert key in audit
    # Public artifacts: events.jsonl, world_snapshot.json, canonical public payloads.
    public_texts = [
        (session_dir / "events.jsonl").read_text(),
        (session_dir / "world_snapshot.json").read_text(),
        json.dumps([r["public_payload"] for r in bus.read_canonical()]),
    ]
    for text in public_texts:
        for secret in SECRETS:
            assert secret not in text, secret
    # Hidden roles never reach a public projection before the game ends.
    for record in bus.read_canonical():
        if record["type"] in ("game_ended", "finale_ended"):
            break
        public = project_knowledge(record["knowledge"], mode="public")
        roles = {i["id"]: i["role_visible"] for i in public["roster"]}
        for pid in hidden_ids:
            if pid not in record["knowledge"]["public_role_reveal_ids"]:
                assert roles[pid] is None, (record["type"], pid)
    return audit


# --- 1. late-game crash ----------------------------------------------------------


def _late_engine(ruleset_id, alive, **config):
    count = 8
    cfg = (
        GameConfig(enable_event_log=False, voice_mode="disabled", **config)
        if ruleset_id == "uk_s3"
        else GameConfig.from_ruleset(ruleset_id, enable_event_log=False, voice_mode="disabled", **config)
    )
    engine = GameEngineAsync(cfg)
    state = _state(count=count, traitors=1, day=12)
    for p in state.players[alive:]:
        p.alive = False
    engine.game_state = state
    engine.gm = QuietGM()
    engine.player_agents = {p.id: NBAgent(p, vote_policy=lambda v, b: max(b["allowed_target_ids"])) for p in state.players}
    engine._parallel_reflection_async = lambda *a: asyncio.sleep(0)
    return engine, state


def test_fallback_accusation_with_no_other_living_player_never_raises() -> None:
    engine, state = _late_engine("uk_s3", alive=1)
    lone = state.alive_players[0]
    assert engine._fallback_public_statement(lone, "accusation", []) is None
    # Defence always has a subject (the speaker).
    assert engine._fallback_public_statement(lone, "defence", ["s1"])["subject_player_id"] == lone.id


@pytest.mark.asyncio
@pytest.mark.parametrize("ruleset_id", PROFILES)
@pytest.mark.parametrize("alive", (1, 2, 3))
async def test_late_round_table_never_crashes(ruleset_id, alive) -> None:
    # The live uk_s3 crash: day-14 Round Table with one living player (no
    # Seer directive, so the fire never opened). Every profile, 1-3 alive.
    engine, state = _late_engine(ruleset_id, alive)
    engine._ensure_secret_traitor = lambda: None  # 1 Traitor: no S4 draw here
    state.phase = GamePhase.ROUNDTABLE
    await engine._run_roundtable_phase_async()
    assert len(state.alive_players) >= 1
    for statement in state.roundtable_statement_history:
        assert statement["stage"] != "accusation" or statement["subject_id"] != statement["speaker_id"]


@pytest.mark.asyncio
async def test_uk_s3_live_crash_scenario_now_ends_without_error(tmp_path, monkeypatch) -> None:
    # Explicit-only uk_s3 (policies off) reproduces the live game: every
    # Traitor banished early, no Seer, the house banished down to one. The
    # old engine raised ``min() iterable argument is empty`` at day 14.
    order = ["p00", "p01", "p02"]

    def policy(voter, ballot):
        allowed = ballot["allowed_target_ids"]
        for pid in order:
            if pid in allowed:
                return pid
        return max(allowed)

    engine, state, _ = _full_engine(
        "uk_s3", tmp_path, monkeypatch, vote_policy=policy, max_days=25,
        director_seer_policy=False, director_sole_traitor_ultimatum_policy=False,
    )
    result = await engine.run_game_async()
    assert result == "UNRESOLVED"
    assert len(state.alive_players) == 1
    assert state.finale.unresolved_reason == "max_days_without_valid_end"


# --- 3. each enabled boundary fires once in a full engine run --------------------


@pytest.mark.asyncio
async def test_uk_s3_full_game_seer_and_ultimatum_fire_once(tmp_path, monkeypatch) -> None:
    # p00 then p01 banished: p02 alone -> sourced sole-Traitor ultimatum.
    def policy(voter, ballot):
        allowed = ballot["allowed_target_ids"]
        for pid in ("p00", "p01"):
            if pid in allowed and state.get_player(pid).alive:
                return pid
        faithful = [pid for pid in allowed if state.get_player(pid).role is Role.FAITHFUL]
        # Never banish the pending Seer candidate: that legitimately resolves as
        # NO_VEST, and which Faithful becomes candidate depends on unseeded
        # mission randomness, so this made the test flaky (~30%).
        pending = {d.candidate_id for d in state.seer_directives if d.candidate_id}
        safe = [pid for pid in faithful if pid not in pending]
        return max(safe or faithful or allowed)

    engine, state, bus = _full_engine(
        "uk_s3", tmp_path, monkeypatch, vote_policy=policy, agent_kwargs=lambda p: {"recruit": True}
    )
    result = await engine.run_game_async()

    ultimatums = [r for r in state.director_recruitment_policy_history if r["status"] == "scheduled"]
    assert len(ultimatums) == 1
    assert ultimatums[0]["mode"] == "sole_traitor_ultimatum" and ultimatums[0]["policy"] == "sole_traitor_ultimatum"
    assert ultimatums[0]["source"] == "sourced" and ultimatums[0]["night"] == 3
    assert state.recruitment_history[0]["night_path"] == "ultimatum_accept_collaborative_murder"
    # Seer: scheduled once, on the mission where the house was one above four.
    seer = _policies(state, "seer")
    assert len(seer) == 1 and seer[0]["status"] == "scheduled"
    assert seer[0]["living_roster"] <= 5
    directive = state.seer_directives[0]
    assert directive.status is SeerDirectiveStatus.RESOLVED
    assert directive.selection_reason == "fallback_suspicion_then_stable_player_id"
    assert state.seer_private_knowledge  # private truthful reveal happened
    assert state.no_murder_final_transition.transition_reason == "seer_post_banishment_complete"
    assert state.finale.status is FinaleStatus.ENDED and result in ("TRAITOR", "FAITHFUL")
    recruit_ids = [p.id for p in state.players if p.was_recruited]
    assert len(recruit_ids) == 1
    audit = _assert_audit_and_no_leaks(bus, state, hidden_ids=recruit_ids)
    assert audit["seer_directives"][0]["status"] == "resolved"


@pytest.mark.asyncio
async def test_uk_s4_full_game_power_end_fires_once(tmp_path, monkeypatch) -> None:
    engine, state, bus = _full_engine("uk_s4", tmp_path, monkeypatch)
    await engine.run_game_async()
    records = _policies(state, "secret_traitor_power_end")
    assert len(records) == 1 and records[0]["status"] == "scheduled" and records[0]["power_end_day"] == 4
    st = state.secret_traitor_record
    assert st["scheduled_power_end_day"] == 4 and st["power_ended_day"] == 4
    assert st["end_reason"] == "regular_traitors_completed_secret_mission"
    modes = [(r["day"], r.get("mode")) for r in state.murder_decision_history]
    assert modes[:3] == [(1, "shortlist"), (2, "shortlist"), (3, "shortlist")]
    assert all(mode == "conclave" for day, mode in modes if day >= 4)
    assert state.finale.status is FinaleStatus.ENDED
    audit = _assert_audit_and_no_leaks(bus, state)
    assert audit["secret_traitor_record"]["power_ended_day"] == 4


@pytest.mark.asyncio
async def test_uk_celebrity_s2_full_game_duel_fires_once(tmp_path, monkeypatch) -> None:
    engine, state, bus = _full_engine(
        "uk_celebrity_s2", tmp_path, monkeypatch, agent_kwargs=lambda p: {"recruit": True}
    )
    await engine.run_game_async()
    records = _policies(state, "duel")
    assert len(records) == 1 and records[0]["status"] == "scheduled" and records[0]["night"] == 1
    assert records[0]["nominator_ids"] == ["p00", "p01"]
    pleaders = records[0]["target_player_ids"]
    assert len(set(pleaders)) == 2
    duel = state.murder_decision_history[0]
    assert duel["mode"] == "duel" and sorted(duel["pleader_ids"]) == sorted(pleaders)
    recruit = duel["recruit_target_id"]
    assert state.get_player(recruit).was_recruited
    assert [d.mode.value for d in state.recruitment_directives].count("duel") == 1
    assert state.finale.status is FinaleStatus.ENDED
    _assert_audit_and_no_leaks(bus, state, hidden_ids=[recruit])


@pytest.mark.asyncio
async def test_ie_s2_full_game_early_recruit_fires_once(tmp_path, monkeypatch) -> None:
    engine, state, bus = _full_engine("ie_s2", tmp_path, monkeypatch, agent_kwargs=lambda p: {"recruit": True})
    await engine.run_game_async()
    records = _policies(state, "early_recruit")
    assert len(records) == 1 and records[0]["status"] == "scheduled" and records[0]["night"] == 1
    target = records[0]["target_player_ids"][0]
    assert state.recruitment_history[0]["night_path"] == "early_recruit_chooses_murder"
    assert state.get_player(target).was_recruited
    assert state.murder_decision_history[0]["chooser_id"] == target
    assert state.finale.status is FinaleStatus.ENDED
    _assert_audit_and_no_leaks(bus, state, hidden_ids=[target])


@pytest.mark.asyncio
async def test_us_s5_full_game_accomplice_trial_and_pardon_fire_once(tmp_path, monkeypatch) -> None:
    engine, state, bus = _full_engine(
        "us_s5_new_blood", tmp_path, monkeypatch, agent_kwargs=lambda p: {"recruit": True, "pardon": True}
    )
    await engine.run_game_async()
    trials = _policies(state, "accomplice_trial")
    assert len(trials) == 1 and trials[0]["status"] == "scheduled" and trials[0]["night"] == 3
    trial = next(r for r in state.murder_decision_history if r.get("mode") == "accomplice_trial")
    assert trial["day"] == 3 and sorted(trial["candidate_ids"]) == sorted(trials[0]["target_player_ids"])
    recruit = trial["recruit_target_id"]
    assert state.get_player(recruit).was_recruited
    pardons = _policies(state, "pardon")
    assert len(pardons) == 1 and pardons[0]["status"] == "granted" and pardons[0]["day"] == 8
    record = state.pardon_record
    assert record["holder_id"] == pardons[0]["holder_id"] and record["day"] == 8
    assert record["status"] == "used" and record["decision_status"] == "submitted"
    pardoned = record["pardoned_player_id"]
    canonical = bus.read_canonical()
    # Day 8: nobody left and no role was revealed (the pardoned player may be
    # banished, and revealed, at a later Round Table).
    assert 8 not in [r["day"] for r in canonical if r["type"] == "player_banished"]
    assert 8 in [r["day"] for r in canonical if r["type"] == "vote_completed"]
    day8 = [r for r in canonical if r["day"] == 8]
    assert pardoned not in day8[-1]["knowledge"]["public_role_reveal_ids"]
    assert state.finale.status is FinaleStatus.ENDED
    audit = _assert_audit_and_no_leaks(bus, state, hidden_ids=[recruit])
    assert audit["pardon_record"]["status"] == "used"


# --- guards: explicit wins, switches, no double scheduling ----------------------


@pytest.mark.asyncio
async def test_explicit_calls_win_and_are_never_doubled(tmp_path, monkeypatch) -> None:
    engine, state, _ = _full_engine(
        "us_s5_new_blood", tmp_path, monkeypatch, agent_kwargs=lambda p: {"recruit": True, "pardon": False}
    )
    engine.schedule_recruitment_directive(
        night=1, mode="accomplice_trial", target_player_id="p05", second_target_player_id="p06"
    )
    engine.grant_pardon(holder_id="p10", day=4)
    await engine.run_game_async()
    assert [d.mode.value for d in state.recruitment_directives].count("accomplice_trial") == 1
    assert _policies(state, "accomplice_trial")[0]["reason"] == "mode_already_scheduled"
    assert _policies(state, "pardon")[0]["reason"] == "already_granted"
    assert state.pardon_record["holder_id"] == "p10" and state.pardon_record["day"] == 4


@pytest.mark.asyncio
async def test_explicit_secret_traitor_power_end_wins(tmp_path, monkeypatch) -> None:
    engine, state, _ = _full_engine("uk_s4", tmp_path, monkeypatch)
    engine.schedule_secret_traitor_power_end(day=6)
    await engine.run_game_async()
    assert _policies(state, "secret_traitor_power_end")[0]["reason"] == "already_scheduled"
    assert state.secret_traitor_record["scheduled_power_end_day"] == 6


@pytest.mark.asyncio
async def test_explicit_night_one_directive_wins(tmp_path, monkeypatch) -> None:
    engine, state, _ = _full_engine("ie_s2", tmp_path, monkeypatch, agent_kwargs=lambda p: {"recruit": True})
    engine.schedule_recruitment_directive(night=1, mode="early_recruit_chooses_murder", target_player_id="p09")
    await engine.run_game_async()
    assert _policies(state, "early_recruit")[0]["reason"] == "night_already_scheduled"
    assert [d.target_player_id for d in state.recruitment_directives if d.night == 1] == ["p09"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ruleset_id,switch,policy",
    [
        ("uk_s3", "director_seer_policy", "seer"),
        ("uk_s4", "director_secret_traitor_power_end_policy", "secret_traitor_power_end"),
        ("uk_celebrity_s2", "director_duel_policy", "duel"),
        ("ie_s2", "director_early_recruit_policy", "early_recruit"),
        ("us_s5_new_blood", "director_accomplice_trial_policy", "accomplice_trial"),
        ("us_s5_new_blood", "director_pardon_policy", "pardon"),
    ],
)
async def test_each_switch_restores_explicit_only(ruleset_id, switch, policy, tmp_path, monkeypatch) -> None:
    engine, state, _ = _full_engine(ruleset_id, tmp_path, monkeypatch, max_days=10, **{switch: False})
    await engine.run_game_async()
    assert _policies(state, policy) == []
    if policy == "seer":
        assert state.seer_directives == []
    if policy == "pardon":
        assert state.pardon_record is None
    if policy == "secret_traitor_power_end":
        assert state.secret_traitor_record["scheduled_power_end_day"] is None


def test_uk_s3_ultimatum_switch_and_profile_gating() -> None:
    assert resolve_ruleset("uk_s3").sole_traitor_ultimatum_policy_applies is True
    for other in PROFILES[1:]:
        # The other four already run the general R3 policy.
        assert resolve_ruleset(other).sole_traitor_ultimatum_policy_applies is False
    engine = GameEngineAsync(
        GameConfig(enable_event_log=False, voice_mode="disabled", director_sole_traitor_ultimatum_policy=False)
    )
    assert engine._director_recruitment_policy_enabled() is False
    engine = GameEngineAsync(GameConfig(enable_event_log=False, voice_mode="disabled"))
    assert engine._director_recruitment_policy_enabled() is True


@pytest.mark.asyncio
async def test_uk_s3_two_traitors_left_gets_no_offer(monkeypatch) -> None:
    # uk_s3 policy is ultimatum-only: a banishment leaving two Traitors is
    # not evaluated (no standard seduction, no record).
    from tests.test_director_recruitment_policy_r3 import _day, _policy_engine

    engine = _policy_engine("uk_s3", traitors=3)
    await _day(engine, monkeypatch, "p00")
    assert engine.game_state.recruitment_directives == []
    assert engine.game_state.director_recruitment_policy_history == []
    await _day_next(engine, monkeypatch, "p01")
    history = engine.game_state.director_recruitment_policy_history
    assert [(r["night"], r["mode"], r["status"]) for r in history] == [(4, "sole_traitor_ultimatum", "scheduled")]


async def _day_next(engine, monkeypatch, banish_id):
    from tests.test_director_recruitment_policy_r3 import _day

    engine.game_state.day += 1
    await _day(engine, monkeypatch, banish_id)


def test_policies_record_provenance_and_source() -> None:
    for name in ("SEER_POLICY_SOURCE", "PARDON_POLICY_SOURCE", "SECRET_TRAITOR_POWER_END_SOURCE",
                 "ACCOMPLICE_TRIAL_SOURCE", "EARLY_RECRUIT_SOURCE", "DUEL_SOURCE"):
        assert getattr(GameEngineAsync, name)
    assert GameEngineAsync.PARDON_POLICY_DAY == 8
    assert GameEngineAsync.SECRET_TRAITOR_POWER_END_DAY == 4
    assert GameEngineAsync.ACCOMPLICE_TRIAL_NIGHT == 3


def test_policy_records_stay_out_of_contestant_tools() -> None:
    from src.traitorsim.mcp.game_tools import get_game_state

    state = _state(count=6, traitors=2, day=3)
    state.director_policy_history = [{"policy": "pardon", "holder_id": "p03", "provenance": "x"}]
    state.pardon_record = {"holder_id": "p03", "day": 8, "status": "granted"}
    for viewer in ("p02", "p03"):
        text = get_game_state({}, {"game_state": state, "player_id": viewer})["content"][0]["text"]
        assert "director_policy" not in text and "provenance" not in text and "pardon_record" not in text

"""P4d: UK S4 Secret Traitor and the per-phase shortlist murder.

Deterministic scripted-engine tests; no provider is ever called. Mechanic
source: traitorsim-research/season-rules-2026-11/uk-s04.yaml
(special_powers.secret_traitor, murder.default) and the S4E12 broadcast check
(evidence/traitorsim/uk-s04-finale/README.md). Details the YAML is silent on
are ``inferred`` detail claims in the uk_s4 profile.
"""

from __future__ import annotations

import json

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    FinaleStatus,
    ShieldGrantRequest,
    ShieldVisibility,
)
from src.traitorsim.core.ruleset_primitives import unsupported_reasons
from src.traitorsim.core.rulesets import (
    RulesetError,
    list_rulesets,
    load_profile,
    resolve_ruleset,
    validate_ruleset,
)
from src.traitorsim.events import EventBus
from src.traitorsim.events.replay import (
    ReplayIntegrityError,
    capture_knowledge_snapshot,
    project_knowledge,
    validate_knowledge,
)
from src.traitorsim.mcp.game_tools import get_game_state

from tests.test_ie_s2_runnable_p4b import QuietGM, ScriptedAgent, _engine, _state

UK4 = "uk_s4"
SECRET = "p03"  # starting Traitors p00..p03; p03 is the Secret Traitor
REGULARS = ["p00", "p01", "p02"]
INFERRED_DETAILS = {
    "twists.enabled:secret_traitor_selection",
    "twists.enabled:secret_traitor_power_end",
    "twists.enabled:secret_traitor_knowledge",
    "murder.mode:shortlist_size",
    "murder.mode:shortlist_invalid_fallback",
    "murder.mode:shortlist_pick",
    "murder.mode:shortlist_shield",
}
SECRETS = ("shortlist", "private murder reasoning", "secret_traitor")


def _uk4_engine(scripts=None, count=10, traitors=4, designate=SECRET, ruleset_id=UK4):
    engine = _engine(_state(count=count, traitors=traitors), ruleset_id=ruleset_id, scripts=scripts)
    if designate is not None:
        engine.designate_secret_traitor(designate)
    return engine


async def _night(engine):
    engine.game_state.phase = GamePhase.TURRET
    await engine._run_turret_phase_async()


def _views(state):
    return capture_knowledge_snapshot(state)


def _raw_profile():
    from importlib import resources

    return json.loads(
        resources.files("src.traitorsim.rulesets").joinpath("uk_s4.json").read_text(encoding="utf-8")
    )


# --- registry, profile and listing --------------------------------------------


def test_secret_traitor_and_shortlist_are_supported_and_uk_s4_runs_approximate() -> None:
    assert unsupported_reasons("twists.enabled", ["secret_traitor"]) == []
    assert unsupported_reasons("murder.mode", "shortlist") == []
    assert unsupported_reasons("murder.pool", "shortlist_only") == []
    # No other twist or murder value became executable.
    for twist in ("fake_start", "intruder", "questioning", "pardon", "known_traitor_count"):
        assert unsupported_reasons("twists.enabled", [twist])
    for mode in ("plain_sight", "face_to_face", "death_match", "blocked"):
        assert unsupported_reasons("murder.mode", mode)
    active = resolve_ruleset(UK4)
    assert active.secret_traitor_enabled is True
    assert active.version == "1.1.0"
    assert active.fidelity_label == "approximate"
    assert active.finale_contract["target_roster"] == 4
    assert GameConfig.from_ruleset(UK4).total_players == 22
    assert GameConfig.from_ruleset(UK4).num_traitors == 4
    gaps = {g["parameter"]: g["reason"] for g in load_profile(UK4)["fidelity"]["gaps"]}
    for detail in INFERRED_DETAILS:
        assert gaps[detail] == "confidence inferred"
    assert not any(reason == "unsupported by engine" for reason in gaps.values())
    rules = set(load_profile(UK4)["fidelity"]["rules"])
    assert {"murder.mode", "murder.pool", "twists.enabled"} <= rules
    for other in ("uk_s3", "ie_s2", "uk_celebrity_s2"):
        assert resolve_ruleset(other).secret_traitor_enabled is False


def test_every_profiles_reasons_after_p4d() -> None:
    suffix = ": registered vocabulary that the engine cannot execute"
    expected = {
        "uk_s3": [],
        "ie_s2": [],
        "uk_celebrity_s2": [],
        "uk_s4": [],
        # Unchanged by P4d.
        "us_s5_new_blood": [
            "unsupported value 'traitor_banish_bonus' for mechanics.prize.adjustments[0]" + suffix,
            "unsupported value 'accomplice_trial' for mechanics.recruitment.modes[2]" + suffix,
            "unsupported value 'last_banishment_before_endgame' for "
            "mechanics.banishment.role_reveal_stops_at" + suffix,
            "unsupported value 'pardon' for mechanics.banishment.override" + suffix,
        ],
    }
    listed = {e["id"]: e for e in list_rulesets()}
    assert {k: v["reasons"] for k, v in listed.items()} == expected
    assert listed[UK4]["status"] == "runnable" and listed[UK4]["fidelity"] == "approximate"
    assert listed["us_s5_new_blood"]["status"] == "unrunnable"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda m: m["murder"].__setitem__("mode", "conclave"),
        lambda m: m["murder"].__setitem__("pool", "alive_faithful"),
        lambda m: m["twists"].__setitem__("enabled", []),
    ],
)
def test_shortlist_and_secret_traitor_only_load_together(mutate) -> None:
    profile = _raw_profile()
    mutate(profile["mechanics"])
    profile["provenance"] = [
        c for c in profile["provenance"] if c["claim"] not in ("murder.mode", "murder.pool", "twists.enabled")
    ]
    with pytest.raises(RulesetError, match="go together"):
        validate_ruleset(profile)


# --- Secret Traitor selection --------------------------------------------------


def test_director_designation_is_validated() -> None:
    engine = _uk4_engine(designate=None)
    for bad, message in (("p05", "living starting Traitor"), ("ghost", "living starting Traitor")):
        with pytest.raises(ValueError, match=message):
            engine.designate_secret_traitor(bad)
    record = engine.designate_secret_traitor("p01")
    assert record["selection"] == {"method": "director"}
    assert engine.game_state.secret_traitor_id == "p01" and engine.game_state.secret_traitor_active
    with pytest.raises(ValueError, match="already designated"):
        engine.designate_secret_traitor("p02")
    # Not available on any other ruleset.
    other = _engine(_state(count=8, traitors=3), ruleset_id="uk_s3")
    with pytest.raises(ValueError, match="not enabled"):
        other.designate_secret_traitor("p00")
    with pytest.raises(ValueError, match="not enabled"):
        other.schedule_secret_traitor_power_end(day=2)


@pytest.mark.asyncio
async def test_undesignated_secret_traitor_is_a_recorded_deterministic_draw() -> None:
    picks = set()
    for _ in range(2):
        engine = _uk4_engine(designate=None)
        await _night(engine)
        record = engine.game_state.secret_traitor_record
        assert record["selection"]["method"] == "draw"
        assert record["selection"]["candidate_order"] == ["p00", "p01", "p02", "p03"]
        assert record["secret_traitor_id"] in record["selection"]["candidate_order"]
        picks.add(record["secret_traitor_id"])
    assert len(picks) == 1  # reproducible


# --- shortlist murder: happy path -----------------------------------------------


@pytest.mark.asyncio
async def test_secret_traitor_writes_three_names_and_regulars_murder_from_them() -> None:
    engine = _uk4_engine(
        scripts={
            SECRET: {"murder": ["p07", "p05", "p09"]},
            "p00": {"murder": ["p09"]},
            "p01": {"murder": ["p09"]},
            "p02": {"murder": ["p05"]},
        }
    )
    state = engine.game_state
    assert engine.current_murder_mode() == "shortlist"
    await _night(engine)
    record = state.murder_decision_history[-1]
    assert record["mode"] == "shortlist"
    assert record["shortlist_author_id"] == SECRET
    assert record["shortlist_ids"] == ["p05", "p07", "p09"]
    assert record["living_traitor_proposer_ids"] == REGULARS
    assert record["selected_target_id"] == "p09"
    assert record["resolution_method"] == "proposal_count"
    assert [p.id for p in state.players if not p.alive] == ["p09"]
    assert state.pending_murder_reveal_player_id == "p09"
    agents = engine.player_agents
    # She writes the list one distinct name at a time from the living Faithfuls.
    calls = agents[SECRET].murder_calls
    assert len(calls) == 3
    assert calls[0]["allowed"] == ["p04", "p05", "p06", "p07", "p08", "p09"]
    assert "p07" not in calls[1]["allowed"] and "p05" not in calls[2]["allowed"]
    # Regulars choose only from the shortlist; nothing about its author.
    for pid in REGULARS:
        assert agents[pid].murder_calls[0]["allowed"] == ["p05", "p07", "p09"]
        assert SECRET not in json.dumps(agents[pid].murder_calls)
    for pid in ("p04", "p05", "p06", "p07", "p08"):
        assert agents[pid].murder_calls == []


@pytest.mark.parametrize(
    "nominations, expected",
    [
        (["p00", "p03", "ghost"], 3),  # Traitors, herself and unknown IDs never listed
        ([None, None, None], 3),
    ],
)
@pytest.mark.asyncio
async def test_illegal_nominations_fall_back_to_legal_living_faithfuls(nominations, expected) -> None:
    engine = _uk4_engine(scripts={SECRET: {"murder": nominations}})
    state = engine.game_state
    state.get_player("p04").alive = False  # dead players are never listed
    state.get_player("p08").stats["social_influence"] = 0.9
    await _night(engine)
    record = state.murder_decision_history[-1]
    shortlist = record["shortlist_ids"]
    assert len(shortlist) == expected == len(set(shortlist))
    faithful_alive = {p.id for p in state.players if p.role is Role.FAITHFUL} - {"p04"}
    assert set(shortlist) <= faithful_alive
    assert "p08" in shortlist  # highest-influence fallback
    assert all(n["status"] in ("invalid", "missing") for n in record["shortlist_nominations"])
    assert record["selected_target_id"] in shortlist


@pytest.mark.asyncio
async def test_regular_pick_off_the_shortlist_is_constrained_to_it() -> None:
    engine = _uk4_engine(
        scripts={
            SECRET: {"murder": ["p05", "p06", "p07"]},
            "p00": {"murder": ["p09"]},  # not on the list
            "p01": {"murder": ["p00"]},  # a Traitor
            "p02": {"murder": [None]},
        }
    )
    state = engine.game_state
    state.get_player("p06").stats["social_influence"] = 0.95
    await _night(engine)
    record = state.murder_decision_history[-1]
    assert [p["status"] for p in record["proposals"]] == ["invalid", "invalid", "missing"]
    assert record["resolution_method"] == "all_invalid_fallback_social_influence_then_player_id"
    assert record["selected_target_id"] == "p06"
    assert [p.id for p in state.players if not p.alive] == ["p06"]


@pytest.mark.asyncio
async def test_short_roster_lists_every_remaining_faithful() -> None:
    engine = _uk4_engine(count=6, scripts={SECRET: {"murder": ["p04", "p05", "p04"]}})
    await _night(engine)
    record = engine.game_state.murder_decision_history[-1]
    assert record["shortlist_ids"] == ["p04", "p05"]
    assert len(record["shortlist_nominations"]) == 2


@pytest.mark.asyncio
async def test_shield_on_the_pick_blocks_the_murder_without_a_substitute() -> None:
    engine = _uk4_engine(
        scripts={SECRET: {"murder": ["p05", "p06", "p07"]}, **{p: {"murder": ["p05"]} for p in REGULARS}}
    )
    state = engine.game_state
    state.apply_shield_grants(
        [ShieldGrantRequest("p05", 1, ShieldVisibility.PRIVATE)], awarded_day=1, maximum_holders=22
    )
    await _night(engine)
    assert all(p.alive for p in state.players)
    assert state.pending_murder_reveal_player_id is None
    assert state.murder_decision_history[-1]["shield_resolution"]
    assert [e["data"] for e in state.events if e["type"] == "SHIELD_PROTECTED"] == [
        {"visibility": "public_safe"}
    ]


# --- power end: murder reverts to conclave ----------------------------------------


@pytest.mark.asyncio
async def test_power_ends_on_the_scheduled_night_and_she_joins_the_conclave() -> None:
    engine = _uk4_engine()
    engine.schedule_secret_traitor_power_end(day=2)
    state = engine.game_state
    await _night(engine)
    assert state.murder_decision_history[-1]["mode"] == "shortlist"
    assert state.secret_traitor_active is True
    state.day = 2
    await _night(engine)
    night_two = state.murder_decision_history[-1]
    assert night_two["mode"] == "conclave"
    assert night_two["living_traitor_proposer_ids"] == ["p00", "p01", "p02", SECRET]
    assert "shortlist_ids" not in night_two
    assert engine.current_murder_mode() == "conclave"
    record = state.secret_traitor_record
    assert record["power_ended_day"] == 2
    assert record["end_reason"] == "regular_traitors_completed_secret_mission"
    # Now every Traitor sees the full team.
    for pid in REGULARS:
        mates = state.private_knowledge_for(pid)["living_traitor_teammates"]
        assert SECRET in [m["id"] for m in mates]
    assert "secret_traitor" not in state.private_knowledge_for(SECRET)
    team = project_knowledge(_views(state), mode="traitor_team", viewer_id="p00")
    assert SECRET in team["living_traitor_team"]
    audience = project_knowledge(_views(state), mode="audience", viewer_id="p04")
    assert {i["id"]: i["role_visible"] for i in audience["roster"]}[SECRET] == "traitor"
    with pytest.raises(ValueError, match="already ended"):
        engine.schedule_secret_traitor_power_end(day=3)


@pytest.mark.asyncio
async def test_power_ends_when_every_regular_traitor_is_gone() -> None:
    engine = _uk4_engine()
    state = engine.game_state
    for pid in REGULARS:
        state.get_player(pid).alive = False
    await _night(engine)
    assert state.secret_traitor_record["end_reason"] == "no_living_regular_traitor"
    assert state.murder_decision_history[-1]["mode"] == "conclave"
    assert state.murder_decision_history[-1]["living_traitor_proposer_ids"] == [SECRET]


@pytest.mark.asyncio
async def test_power_ends_when_the_secret_traitor_is_gone() -> None:
    engine = _uk4_engine()
    state = engine.game_state
    state.get_player(SECRET).alive = False
    await _night(engine)
    assert state.secret_traitor_record["end_reason"] == "secret_traitor_eliminated"
    assert state.murder_decision_history[-1]["mode"] == "conclave"


# --- hidden-role / knowledge-view safety ------------------------------------------


@pytest.mark.asyncio
async def test_secret_traitor_identity_is_absent_from_every_unauthorised_view() -> None:
    engine = _uk4_engine(scripts={SECRET: {"murder": ["p05", "p06", "p07"]}})
    state = engine.game_state
    await _night(engine)
    state.phase = GamePhase.BREAKFAST
    await engine._run_breakfast_phase_async()
    victim = state.murder_decision_history[-1]["selected_target_id"]
    assert victim in state.publicly_revealed_role_ids  # breakfast publication intact

    snapshot = _views(state)
    assert snapshot["concealed_traitor_ids"] == [SECRET]
    assert snapshot["living_traitor_team"] == ["p00", "p01", "p02", SECRET]
    validate_knowledge(snapshot)

    # She knows the regulars.
    own = state.private_knowledge_for(SECRET)
    assert [m["id"] for m in own["living_traitor_teammates"]] == REGULARS
    assert own["secret_traitor"] == {"active": True}
    her_view = project_knowledge(snapshot, mode="traitor_team", viewer_id=SECRET)
    assert her_view["living_traitor_team"] == ["p00", "p01", "p02", SECRET]

    # Regular Traitors do not know her.
    for pid in REGULARS:
        knowledge = state.private_knowledge_for(pid)
        assert SECRET not in [m["id"] for m in knowledge["living_traitor_teammates"]]
        assert "secret_traitor" not in knowledge
        text = get_game_state({}, {"game_state": state, "player_id": pid})["content"][0]["text"]
        assert "secret_traitor" not in text
        for mode in ("contestant", "traitor_team"):
            view = project_knowledge(snapshot, mode=mode, viewer_id=pid)
            assert SECRET not in view["living_traitor_team"]
            assert {i["id"]: i["role_visible"] for i in view["roster"]}[SECRET] is None

    # Faithfuls, public and audience views are blind to her.
    living_faithful = [p.id for p in state.alive_players if p.role is Role.FAITHFUL]
    for pid in living_faithful:
        text = get_game_state({}, {"game_state": state, "player_id": pid})["content"][0]["text"]
        assert "living_traitor_teammates" not in text
        for secret in SECRETS:
            assert secret not in text
        view = project_knowledge(snapshot, mode="contestant", viewer_id=pid)
        assert {i["id"]: i["role_visible"] for i in view["roster"]}[SECRET] is None
        assert "living_traitor_team" not in view
    public = project_knowledge(snapshot, mode="public")
    assert {i["id"]: i["role_visible"] for i in public["roster"]}[SECRET] is None
    audience = project_knowledge(snapshot, mode="audience", viewer_id="p04")
    assert SECRET not in audience["living_traitor_team"]
    roles = {i["id"]: i["role_visible"] for i in audience["roster"]}
    assert roles[SECRET] is None and roles["p00"] == "traitor"
    for view in (public, audience):
        assert "concealed_traitor_ids" not in view


def test_malformed_concealed_knowledge_fails_closed() -> None:
    engine = _uk4_engine()
    snapshot = _views(engine.game_state)
    for bad in ([], ["p05"], ["p00", "p01", "p02", SECRET], [SECRET, SECRET]):
        corrupted = json.loads(json.dumps(snapshot))
        corrupted["concealed_traitor_ids"] = bad
        with pytest.raises(ReplayIntegrityError):
            validate_knowledge(corrupted)


def test_snapshots_of_other_games_carry_no_concealed_field() -> None:
    engine = _engine(_state(count=8, traitors=3), ruleset_id="uk_s3")
    assert "concealed_traitor_ids" not in _views(engine.game_state)


@pytest.mark.asyncio
async def test_recruit_choice_never_reaches_faithful_views_and_recruit_does_not_learn_her() -> None:
    engine = _uk4_engine(scripts={"p04": {"recruit": True}})
    state = engine.game_state
    state.phase = GamePhase.TURRET
    engine.schedule_recruitment_directive(night=1, mode="standard", target_player_id="p04")
    await engine._run_turret_phase_async()
    assert state.get_player("p04").role is Role.TRAITOR
    assert state.recruitment_history[-1]["night_path"] == "standard_recruitment_no_murder"
    # The recruit joins the regulars' view, not the Secret Traitor's identity.
    mates = [m["id"] for m in state.private_knowledge_for("p04")["living_traitor_teammates"]]
    assert mates == REGULARS
    assert "p04" in [m["id"] for m in state.private_knowledge_for(SECRET)["living_traitor_teammates"]]
    snapshot = _views(state)
    for pid in ("p05", "p06", "p07"):
        view = project_knowledge(snapshot, mode="contestant", viewer_id=pid)
        roles = {i["id"]: i["role_visible"] for i in view["roster"]}
        assert roles["p04"] is None and roles[SECRET] is None
        text = get_game_state({}, {"game_state": state, "player_id": pid})["content"][0]["text"]
        assert "private recruitment" not in text and "living_traitor_teammates" not in text
    # Next night she still writes the list, now to four regulars.
    state.day = 2
    await _night(engine)
    assert state.murder_decision_history[-1]["living_traitor_proposer_ids"] == ["p00", "p01", "p02", "p04"]


# --- uk_s3 behaviour unchanged ----------------------------------------------------


@pytest.mark.asyncio
async def test_uk_s3_conclave_and_round_table_reveal_are_unchanged() -> None:
    engine = _engine(_state(count=8, traitors=3), ruleset_id="uk_s3")
    state = engine.game_state
    assert engine.current_murder_mode() == "conclave"
    assert resolve_ruleset("uk_s3").round_table_reveal_stops_at_final is False
    await _night(engine)
    record = state.murder_decision_history[-1]
    assert "mode" not in record and "shortlist_ids" not in record
    assert record["living_traitor_proposer_ids"] == ["p00", "p01", "p02"]
    assert state.secret_traitor_record is None
    for pid in ("p00", "p01", "p02"):
        assert len(state.private_knowledge_for(pid)["living_traitor_teammates"]) == 2


# --- full scripted uk_s4 game -----------------------------------------------------


def _full_game_policy(engine):
    """Never vote out p01/p02 (two regulars); otherwise highest living ID."""

    def policy(voter, ballot):
        allowed = [pid for pid in ballot["allowed_target_ids"] if pid not in ("p01", "p02")]
        return max(allowed or ballot["allowed_target_ids"])

    return policy


@pytest.mark.asyncio
async def test_full_scripted_uk_s4_game_runs_through_the_reveal_to_a_fire_at_four(
    tmp_path, monkeypatch
) -> None:
    import src.traitorsim.core.game_engine_async as engine_module

    def forbidden(*a, **k):
        raise AssertionError("no provider/agent backend may be created")

    monkeypatch.setattr(engine_module, "create_player_backend", forbidden)
    config = GameConfig.from_ruleset(UK4, voice_mode="disabled", max_days=25)
    bus = EventBus(session_id="uk_s4_p4d", base_dir=tmp_path)
    engine = GameEngineAsync(config, event_bus=bus)
    state = _state(count=22, traitors=4, day=1)
    engine.game_state = state
    engine.gm = QuietGM()
    policy = _full_game_policy(engine)
    engine.player_agents = {p.id: ScriptedAgent(p, vote_policy=policy) for p in state.players}
    engine.designate_secret_traitor(SECRET)
    engine.schedule_secret_traitor_power_end(day=4)

    result = await engine.run_game_async()

    modes = [(r["day"], r.get("mode")) for r in state.murder_decision_history]
    assert modes[:3] == [(1, "shortlist"), (2, "shortlist"), (3, "shortlist")]
    assert all(mode == "conclave" for day, mode in modes if day >= 4)
    for record in state.murder_decision_history[:3]:
        assert len(record["shortlist_ids"]) == 3
        assert record["selected_target_id"] in record["shortlist_ids"]
        assert SECRET not in record["living_traitor_proposer_ids"]
    assert SECRET in state.murder_decision_history[3]["living_traitor_proposer_ids"] or not state.get_player(SECRET).alive
    record = state.secret_traitor_record
    assert record["power_ended_day"] == 4
    assert record["end_reason"] == "regular_traitors_completed_secret_mission"

    # Fire entered at exactly four.
    transition = state.no_murder_final_transition
    assert transition.target_roster == 4 and transition.target_match is True
    assert state.finale.initial_roster_ids == transition.surviving_roster_ids
    assert len(state.finale.initial_roster_ids) == 4
    assert state.finale.status is FinaleStatus.ENDED
    assert result in ("TRAITOR", "FAITHFUL")
    assert state.prize_award["currency"] == "GBP"
    assert state.prize_award["beneficiary"] == "personal"
    assert state.prize_award["recipient_role"] == result.lower()

    # No role reveal from the final Round Table onward (broadcast 00:41:37).
    records = bus.read_canonical()
    banished = [r["public_payload"] for r in records if r["type"] == "player_banished"]
    assert banished[-1]["role_revealed"] is False and "role" not in banished[-1]
    assert all(b["role_revealed"] is True for b in banished[:-1])
    final_rt_id = banished[-1]["player_id"]
    assert final_rt_id not in state.publicly_revealed_role_ids
    for finalist in state.finale.banished_player_ids:
        assert finalist not in state.publicly_revealed_role_ids
    finalist_events = [r["public_payload"] for r in records if r["type"] == "finalist_banished"]
    assert all(e["role_revealed"] is False for e in finalist_events)

    # Before the reveal no record's audience or public view knew her.
    # Her power ends at the day-4 night, so concealment covers days 1-4 up to
    # that Turret and never reappears afterwards.
    concealed_idx = [i for i, r in enumerate(records) if "concealed_traitor_ids" in r["knowledge"]]
    assert concealed_idx and concealed_idx == list(range(concealed_idx[0], concealed_idx[-1] + 1))
    assert all(records[i]["day"] <= 4 for i in concealed_idx)
    assert all(r["day"] >= 4 for r in records[concealed_idx[-1] + 1 :])
    for i in concealed_idx:
        knowledge = records[i]["knowledge"]
        audience = project_knowledge(knowledge, mode="audience", viewer_id="p04")
        assert SECRET not in audience["living_traitor_team"]
        public = project_knowledge(knowledge, mode="public")
        assert {x["id"]: x["role_visible"] for x in public["roster"]}[SECRET] is None
    # EventBus validation accepted every record; murders and the end published.
    murdered = [r for r in records if r["type"] == "player_murdered"]
    assert len(murdered) == len(state.murdered_players)
    public_text = json.dumps([r["public_payload"] for r in records])
    for secret in SECRETS:
        assert secret not in public_text
    assert any(r["type"] == "game_ended" for r in records)

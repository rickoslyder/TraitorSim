"""P4f: New Blood's Accomplice trial and pardon; us_s5_new_blood runs.

Deterministic scripted-engine tests; no provider is ever called. Source:
traitorsim-research/season-rules-2026-11/us-s05-new-blood.yaml
(``recruitment.accomplice_trial``: two candidates, one cloaked, one murdered;
``banishment.pardon_override``: the mission winner may undo one banishment).
Silent details are ``inferred`` detail claims in the profile.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    FinaleStatus,
    RecruitmentMode,
    RecruitmentStatus,
    ShieldGrantRequest,
    ShieldVisibility,
)
from src.traitorsim.core.ruleset_primitives import unsupported_reasons
from src.traitorsim.core.rulesets import list_rulesets, load_profile, resolve_ruleset
from src.traitorsim.events import EventBus
from src.traitorsim.events.replay import capture_knowledge_snapshot, project_knowledge
from src.traitorsim.mcp.game_tools import decide_recruitment, get_game_state
from tests.test_ie_s2_runnable_p4b import QuietGM, ScriptedAgent, _state

NB = "us_s5_new_blood"
TRIAL = RecruitmentMode.ACCOMPLICE_TRIAL.value
BONUS = 15000.0
INFERRED_DETAILS = {
    "recruitment.modes:accomplice_trial_candidates",
    "recruitment.modes:accomplice_trial_choice",
    "recruitment.modes:accomplice_trial_decline",
    "recruitment.modes:accomplice_trial_shield",
    "banishment.override:pardon_holder",
    "banishment.override:pardon_uses",
    "banishment.override:pardon_timing",
    "banishment.override:pardon_fallback",
    "banishment.override:pardon_role_hidden",
}
SECRETS = ("candidate", "recruit_target", "private murder reasoning", "private recruitment", "pardon")


class NBAgent(ScriptedAgent):
    """ScriptedAgent plus a scripted pardon answer."""

    def __init__(self, player, *, pardon=None, **kwargs):
        super().__init__(player, **kwargs)
        self.pardon = pardon
        self.pardon_calls = []

    async def decide_pardon_async(self, *, day, banished_player_id):
        self.pardon_calls.append({"day": day, "banished_player_id": banished_player_id})
        assert self.tool_context["active_pardon_offer"] == {
            "day": day,
            "banished_player_id": banished_player_id,
        }
        return self.pardon


def _nb_engine(*, count=8, traitors=2, day=1, scripts=None, ruleset_id=NB, event_bus=None, **config):
    if ruleset_id == "uk_s3":
        cfg = GameConfig(enable_event_log=event_bus is not None, voice_mode="disabled", **config)
    else:
        cfg = GameConfig.from_ruleset(
            ruleset_id, enable_event_log=event_bus is not None, voice_mode="disabled", **config
        )
    engine = GameEngineAsync(cfg, event_bus=event_bus)
    state = _state(count=count, traitors=traitors, day=day)
    engine.game_state = state
    engine.gm = QuietGM()
    scripts = scripts or {}
    engine.player_agents = {p.id: NBAgent(p, **scripts.get(p.id, {})) for p in state.players}
    return engine


async def _trial_night(engine, a="p03", b="p04", night=None):
    state = engine.game_state
    state.phase = GamePhase.TURRET
    engine.schedule_recruitment_directive(
        night=state.day if night is None else night,
        mode=TRIAL,
        target_player_id=a,
        second_target_player_id=b,
    )
    await engine._run_turret_phase_async()


def _stub_roundtable(engine, monkeypatch, banish_id):
    voters = [p.id for p in engine.game_state.alive_players if p.id != banish_id]
    monkeypatch.setattr(engine, "_run_public_deliberation_async", lambda: asyncio.sleep(0, result=[]))
    monkeypatch.setattr(
        engine,
        "_collect_votes_parallel_async",
        lambda **kw: asyncio.sleep(0, result={v: banish_id for v in voters}),
    )
    monkeypatch.setattr(
        engine,
        "_resolve_vote_tie_async",
        lambda counts, votes: asyncio.sleep(0, result=(banish_id, votes, {"revote_triggered": False})),
    )
    monkeypatch.setattr(engine, "_parallel_reflection_async", lambda *a: asyncio.sleep(0))


async def _roundtable(engine, monkeypatch, banish_id):
    engine.game_state.phase = GamePhase.ROUNDTABLE
    _stub_roundtable(engine, monkeypatch, banish_id)
    await engine._run_roundtable_phase_async()


# --- registry, profile and listing --------------------------------------------


def test_accomplice_trial_and_pardon_are_supported_and_nothing_else_moved() -> None:
    assert unsupported_reasons("recruitment.modes", [TRIAL]) == []
    assert unsupported_reasons("banishment.override", "pardon") == []
    assert unsupported_reasons("banishment.override", "none") == []
    for mode in ("blackmail", "cloak_one_of_two", "midnight_plea"):
        assert unsupported_reasons("recruitment.modes", [mode])
    # The twist vocabulary entry for a pardon stays unexecutable; New Blood
    # models it as the banishment override only.
    assert unsupported_reasons("twists.enabled", ["pardon"])


def test_us_s5_new_blood_runs_approximate_with_inferred_details_as_gaps() -> None:
    active = resolve_ruleset(NB)
    assert active.version == "1.2.0"
    assert active.fidelity_label == "approximate"
    assert active.accomplice_trial_enabled is True and active.pardon_enabled is True
    assert active.duel_enabled is False and active.early_recruit_enabled is False
    assert active.traitor_banish_bonus == BONUS
    assert active.finale_contract["target_roster"] == 5
    config = GameConfig.from_ruleset(NB)
    assert (config.total_players, config.num_traitors) == (22, 2)
    fidelity = load_profile(NB)["fidelity"]
    gaps = {g["parameter"]: g["reason"] for g in fidelity["gaps"]}
    for detail in INFERRED_DETAILS:
        assert gaps[detail] == "confidence inferred"
    # The sourced trial is a fan-wiki detail claim, accepted by policy.
    assert "recruitment.modes:accomplice_trial" not in gaps
    assert "banishment.override" in fidelity["rules"]
    assert "unsupported by engine" not in gaps.values()
    # The poisoned chalice and the other skins stay omitted.
    assert gaps["murder.variants:poisoned_chalice"] == "season mechanic not modelled"


def test_every_profile_is_runnable_and_only_new_blood_enables_the_p4f_mechanics() -> None:
    listed = {e["id"]: e for e in list_rulesets()}
    assert {k: (v["status"], v["reasons"], v["fidelity"]) for k, v in listed.items()} == {
        k: ("runnable", [], "approximate")
        for k in ("uk_s3", "ie_s2", "uk_celebrity_s2", "uk_s4", NB)
    }
    for other in ("uk_s3", "ie_s2", "uk_celebrity_s2", "uk_s4"):
        active = resolve_ruleset(other)
        assert active.accomplice_trial_enabled is False
        assert active.pardon_enabled is False
        assert active.mechanics["banishment"]["override"] == "none"


# --- accomplice trial: happy path ----------------------------------------------


@pytest.mark.asyncio
async def test_traitors_cloak_one_accomplice_and_murder_the_other_on_a_later_night() -> None:
    # Katie and Xavier: episode 3, not night one.
    engine = _nb_engine(
        day=3,
        scripts={
            "p00": {"murder": ["p04"]},
            "p01": {"murder": ["p04"]},
            "p03": {"recruit": True},
            "p04": {"recruit": True},
        },
    )
    state = engine.game_state
    await _trial_night(engine)

    katie, xavier = state.get_player("p03"), state.get_player("p04")
    assert katie.role is Role.TRAITOR and katie.was_recruited
    assert xavier.role is Role.FAITHFUL and not xavier.alive
    assert [p.id for p in state.players if not p.alive] == ["p04"]  # exactly one murder
    assert state.pending_murder_reveal_player_id == "p04"
    record = state.murder_decision_history[-1]
    assert len(state.murder_decision_history) == 1
    assert record["mode"] == TRIAL
    assert record["candidate_ids"] == ["p03", "p04"] and "pleader_ids" not in record
    assert record["recruit_target_id"] == "p03" and record["selected_target_id"] == "p04"
    assert record["resolution_status"] == "murdered"
    history = state.recruitment_history[-1]
    assert history["night_path"] == "accomplice_recruit_accepted_reject_murdered"
    assert history["accomplice_candidate_ids"] == ["p03", "p04"]
    directive = state.recruitment_directives[0]
    assert directive.status is RecruitmentStatus.RESOLVED
    assert directive.directive_id == "recruitment-night-003-accomplice_trial-p03-p04"
    agents = engine.player_agents
    assert agents["p00"].murder_calls == [{"allowed": ["p03", "p04"], "prior": []}]
    for pid in ("p02", "p03", "p04", "p05"):
        assert agents[pid].murder_calls == []
    for agent in agents.values():
        assert "active_recruitment_offer" not in agent.tool_context


@pytest.mark.asyncio
async def test_only_original_traitors_decide_who_joins_the_turret() -> None:
    engine = _nb_engine(
        day=4,
        scripts={"p00": {"murder": ["p05"]}, "p02": {"murder": ["p04"]}, "p05": {"recruit": True}},
    )
    recruit = engine.game_state.get_player("p02")
    recruit.role, recruit.was_recruited = Role.TRAITOR, True
    await _trial_night(engine, a="p04", b="p05")
    record = engine.game_state.murder_decision_history[-1]
    assert record["living_traitor_proposer_ids"] == ["p00", "p01"]
    assert engine.player_agents["p02"].murder_calls == []
    # p00 says p05, p01 (default) says p04: a tie falls back to influence then ID.
    assert record["resolution_method"] == "proposal_count_then_social_influence_then_player_id"


@pytest.mark.asyncio
async def test_recruited_traitors_decide_when_no_original_is_alive() -> None:
    engine = _nb_engine(day=4, scripts={"p02": {"murder": ["p04"]}, "p05": {"recruit": True}})
    state = engine.game_state
    state.get_player("p00").alive = False
    state.get_player("p01").alive = False
    recruit = state.get_player("p02")
    recruit.role, recruit.was_recruited = Role.TRAITOR, True
    await _trial_night(engine, a="p04", b="p05")
    record = state.murder_decision_history[-1]
    assert record["living_traitor_proposer_ids"] == ["p02"]
    assert record["selected_target_id"] == "p04"
    assert state.get_player("p05").role is Role.TRAITOR


# --- accomplice trial: edge cases -----------------------------------------------


@pytest.mark.asyncio
async def test_declined_offer_still_murders_the_other_accomplice_only() -> None:
    engine = _nb_engine(
        scripts={"p00": {"murder": ["p04"]}, "p01": {"murder": ["p04"]}, "p03": {"recruit": False}}
    )
    state = engine.game_state
    await _trial_night(engine)
    assert state.get_player("p03").role is Role.FAITHFUL and not state.get_player("p03").was_recruited
    assert [p.id for p in state.players if not p.alive] == ["p04"]
    assert state.recruitment_history[-1]["night_path"] == "accomplice_recruit_declined_reject_murdered"


@pytest.mark.asyncio
async def test_missing_answer_accepts_and_shield_blocks_the_reject_murder() -> None:
    engine = _nb_engine(scripts={"p00": {"murder": ["p04"]}, "p01": {"murder": ["p04"]}})
    state = engine.game_state
    state.apply_shield_grants(
        [ShieldGrantRequest("p04", 1, ShieldVisibility.PRIVATE)], awarded_day=1, maximum_holders=22
    )
    await _trial_night(engine)  # p03 returns no answer
    history = state.recruitment_history[-1]
    assert history["decision_status"] == "technical_fallback" and history["decision"] is True
    assert state.get_player("p03").role is Role.TRAITOR
    assert all(p.alive for p in state.players)  # no substitute victim
    assert state.pending_murder_reveal_player_id is None
    assert history["night_path"] == "accomplice_recruit_accepted_reject_murdered_shield_protected"


@pytest.mark.parametrize(
    "a, b, message",
    [
        ("p03", "p03", "two distinct"),
        ("p03", None, "exactly two"),
        ("p00", "p03", "must be Faithful"),
        ("p03", "ghost", "known player"),
    ],
)
def test_accomplice_candidates_are_validated_at_scheduling(a, b, message) -> None:
    engine = _nb_engine()
    with pytest.raises(ValueError, match=message):
        engine.schedule_recruitment_directive(night=1, mode=TRIAL, target_player_id=a, second_target_player_id=b)
    assert engine.game_state.recruitment_directives == []


@pytest.mark.parametrize("ruleset_id", ["uk_s3", "ie_s2", "uk_celebrity_s2"])
def test_accomplice_trial_needs_the_ruleset_mode(ruleset_id) -> None:
    engine = _nb_engine(ruleset_id=ruleset_id, traitors=3 if ruleset_id == "ie_s2" else 2)
    with pytest.raises(ValueError, match="accomplice_trial is not enabled"):
        engine.schedule_recruitment_directive(
            night=1, mode=TRIAL, target_player_id="p03", second_target_player_id="p04"
        )
    assert engine.game_state.recruitment_directives == []


@pytest.mark.asyncio
async def test_forged_or_stale_trial_directive_is_rejected_at_runtime() -> None:
    engine = _nb_engine()
    state = engine.game_state
    directive = engine.schedule_recruitment_directive(
        night=1, mode=TRIAL, target_player_id="p03", second_target_player_id="p04"
    )
    directive.second_target_player_id = "p05"
    state.phase = GamePhase.TURRET
    with pytest.raises(ValueError, match="malformed"):
        await engine._run_turret_phase_async()
    assert directive.status is RecruitmentStatus.REJECTED
    assert all(p.alive for p in state.players)
    assert state.get_player("p03").role is Role.FAITHFUL


def test_mcp_decide_recruitment_accepts_the_trial_mode_only_from_the_target() -> None:
    state = _state(count=8, traitors=2)
    state.phase = GamePhase.TURRET
    offer = {
        "directive_id": "recruitment-night-001-accomplice_trial-p03-p04",
        "night": 1,
        "mode": TRIAL,
        "target_player_id": "p03",
    }
    args = {"directive_id": offer["directive_id"], "mode": TRIAL, "decision": True, "reasoning": "Yes."}
    other = {"player": state.get_player("p04"), "player_id": "p04", "game_state": state, "active_recruitment_offer": dict(offer)}
    assert decide_recruitment(dict(args), other)["isError"] is True
    context = {"player": state.get_player("p03"), "player_id": "p03", "game_state": state, "active_recruitment_offer": dict(offer)}
    assert "isError" not in decide_recruitment(dict(args), context)
    assert context["recruitment_decision_result"]["mode"] == TRIAL


@pytest.mark.asyncio
async def test_accomplice_choice_never_reaches_faithful_or_public_views() -> None:
    engine = _nb_engine(
        scripts={"p00": {"murder": ["p04"]}, "p01": {"murder": ["p04"]}, "p03": {"recruit": True}}
    )
    state = engine.game_state
    await _trial_night(engine)
    state.phase = GamePhase.BREAKFAST
    await engine._run_breakfast_phase_async()
    assert "p04" in state.publicly_revealed_role_ids  # breakfast publication intact

    snapshot = capture_knowledge_snapshot(state)
    for viewer in ("p02", "p05", "p06", "p07"):
        text = get_game_state({}, {"game_state": state, "player_id": viewer})["content"][0]["text"]
        payload = json.loads(text)
        assert payload["private_knowledge"]["own_role"]["role"] == "faithful"
        assert "living_traitor_teammates" not in payload["private_knowledge"]
        view = project_knowledge(snapshot, mode="contestant", viewer_id=viewer)
        assert {i["id"]: i["role_visible"] for i in view["roster"]}["p03"] is None
        assert "living_traitor_team" not in view
        for secret in SECRETS:
            assert secret not in text and secret not in json.dumps(view)
    public = project_knowledge(snapshot, mode="public")
    assert {i["id"]: i["role_visible"] for i in public["roster"]}["p03"] is None
    team = project_knowledge(snapshot, mode="traitor_team", viewer_id="p00")
    assert team["living_traitor_team"] == ["p00", "p01", "p03"]
    assert [e["data"] for e in state.events if e["type"] == "RECRUITMENT"] == [{"visibility": "public_safe"}]


# --- pardon ---------------------------------------------------------------------


def test_pardon_grant_is_validated() -> None:
    uk = _nb_engine(ruleset_id="uk_s3", traitors=3)
    with pytest.raises(ValueError, match="pardon is not enabled"):
        uk.grant_pardon(holder_id="p05", day=1)
    engine = _nb_engine(day=3)
    with pytest.raises(ValueError, match="current or future"):
        engine.grant_pardon(holder_id="p05", day=2)
    with pytest.raises(ValueError, match="living player"):
        engine.grant_pardon(holder_id="ghost", day=3)
    engine.game_state.get_player("p06").alive = False
    with pytest.raises(ValueError, match="living player"):
        engine.grant_pardon(holder_id="p06", day=3)
    assert engine.game_state.pardon_record is None
    record = engine.grant_pardon(holder_id="p05", day=3)
    assert record["status"] == "granted" and record["holder_id"] == "p05"
    with pytest.raises(ValueError, match="already been granted"):
        engine.grant_pardon(holder_id="p07", day=4)


@pytest.mark.asyncio
async def test_pardon_undoes_the_banishment_before_any_reveal(monkeypatch, tmp_path) -> None:
    # Victor: the vote fell on him, the holder pardoned him, he stayed.
    engine = _nb_engine(
        day=6,
        scripts={"p05": {"pardon": True}},
        event_bus=EventBus(session_id="p4f_pardon", base_dir=tmp_path / "bus"),
    )
    state = engine.game_state
    announced = []

    async def announce(*a, **k):
        announced.append(a)
        return "banished"

    engine.gm.announce_banishment_async = announce
    state.prize_pot = 100000.0
    engine.grant_pardon(holder_id="p05", day=6)
    await _roundtable(engine, monkeypatch, "p00")  # a Traitor, so a bonus would be due

    victor = state.get_player("p00")
    assert victor.alive and victor.role is Role.TRAITOR
    assert state.banished_players == [] and announced == []
    assert "p00" not in state.publicly_revealed_role_ids
    assert state.prize_pot == 100000.0 and state.prize_adjustment_history == []
    assert engine.player_agents["p05"].pardon_calls == [{"day": 6, "banished_player_id": "p00"}]
    assert "active_pardon_offer" not in engine.player_agents["p05"].tool_context
    record = state.pardon_record
    assert record["status"] == "used" and record["pardoned_player_id"] == "p00"
    assert record["decision_status"] == "submitted"
    assert state.to_export_dict()["pardon_record"] == record
    assert state.vote_history[-1] == {v: "p00" for v in [p.id for p in state.players] if v != "p00"}
    events = [e for e in state.events if e["type"] == "BANISHMENT_PARDONED"]
    assert len(events) == 1 and events[0]["target"] == "p00"
    assert "role" not in events[0]["data"]
    # EventBus validation accepted a completed vote with no banishment.
    records = engine.event_bus.read_canonical()
    assert [r["type"] for r in records if r["type"] in ("vote_completed", "player_banished")] == [
        "vote_completed"
    ]
    assert "traitor" not in json.dumps([r["public_payload"] for r in records])
    # The pardon is spent: a later Round Table banishes normally.
    await _roundtable(engine, monkeypatch, "p07")
    assert not state.get_player("p07").alive
    assert engine.player_agents["p05"].pardon_calls == [{"day": 6, "banished_player_id": "p00"}]


@pytest.mark.asyncio
async def test_pardoned_traitors_role_never_reaches_player_views(monkeypatch) -> None:
    engine = _nb_engine(day=6, scripts={"p05": {"pardon": True}})
    state = engine.game_state
    engine.grant_pardon(holder_id="p05", day=6)
    await _roundtable(engine, monkeypatch, "p01")
    snapshot = capture_knowledge_snapshot(state)
    for viewer in ("p02", "p03", "p05"):  # Faithfuls, including the holder
        view = project_knowledge(snapshot, mode="contestant", viewer_id=viewer)
        assert {i["id"]: i["role_visible"] for i in view["roster"]}["p01"] is None
        payload = json.loads(get_game_state({}, {"game_state": state, "player_id": viewer})["content"][0]["text"])
        assert "living_traitor_teammates" not in payload["private_knowledge"]
        assert payload["recent_banishments"] == []
    public = project_knowledge(snapshot, mode="public")
    assert {i["id"]: i["role_visible"] for i in public["roster"]}["p01"] is None


@pytest.mark.parametrize(
    "answer, status, decision_status",
    [
        (False, "declined", "submitted"),
        (None, "declined", "technical_fallback_banishment_stands"),
        ("yes", "declined", "technical_fallback_banishment_stands"),
    ],
)
@pytest.mark.asyncio
async def test_declined_or_malformed_pardon_lets_the_banishment_stand(
    monkeypatch, answer, status, decision_status
) -> None:
    engine = _nb_engine(day=6, scripts={"p05": {"pardon": answer}})
    state = engine.game_state
    state.prize_pot = 100000.0
    engine.grant_pardon(holder_id="p05", day=6)
    await _roundtable(engine, monkeypatch, "p00")
    assert not state.get_player("p00").alive
    assert "p00" in state.publicly_revealed_role_ids
    assert state.prize_pot == 100000.0 + BONUS
    assert state.pardon_record["status"] == status
    assert state.pardon_record["decision_status"] == decision_status
    assert not [e for e in state.events if e["type"] == "BANISHMENT_PARDONED"]


@pytest.mark.asyncio
async def test_pardon_is_offered_only_on_its_day_and_expires_unused(monkeypatch) -> None:
    engine = _nb_engine(day=5, scripts={"p05": {"pardon": True}})
    state = engine.game_state
    engine.grant_pardon(holder_id="p05", day=6)
    await _roundtable(engine, monkeypatch, "p07")  # day 5: not offered
    assert not state.get_player("p07").alive
    assert engine.player_agents["p05"].pardon_calls == []
    assert state.pardon_record["status"] == "granted"
    state.day = 7  # day 6 Round Table never happened (e.g. skipped)
    await _roundtable(engine, monkeypatch, "p06")
    assert not state.get_player("p06").alive
    assert state.pardon_record["status"] == "expired_unused"
    assert engine.player_agents["p05"].pardon_calls == []


@pytest.mark.asyncio
async def test_pardon_holder_who_left_cannot_pardon(monkeypatch) -> None:
    engine = _nb_engine(day=6, scripts={"p05": {"pardon": True}})
    state = engine.game_state
    engine.grant_pardon(holder_id="p05", day=6)
    state.get_player("p05").alive = False
    await _roundtable(engine, monkeypatch, "p07")
    assert not state.get_player("p07").alive
    assert state.pardon_record["status"] == "expired_holder_gone"


@pytest.mark.asyncio
async def test_pardon_on_the_last_pre_endgame_banishment_keeps_the_roster_above_five(monkeypatch) -> None:
    engine = _nb_engine(day=9, scripts={"p05": {"pardon": True}})
    state = engine.game_state
    for pid in ("p07", "p06"):
        state.get_player(pid).alive = False  # 6 alive
    engine.grant_pardon(holder_id="p05", day=9)
    await _roundtable(engine, monkeypatch, "p00")
    assert len(state.alive_players) == 6
    assert state.no_murder_final_transition.active is False
    assert "p00" not in state.publicly_revealed_role_ids


@pytest.mark.asyncio
async def test_unused_pardon_expires_at_the_fire_and_fire_banishments_are_unchanged() -> None:
    engine = _nb_engine(count=5, traitors=2, day=10, scripts={"p04": {"pardon": True}})
    state = engine.game_state
    engine.grant_pardon(holder_id="p04", day=10)
    state.phase = GamePhase.ROUNDTABLE
    assert engine._enter_finale_at_entry_count(reason="test_entry") is True
    assert state.pardon_record["status"] == "expired_finale"
    state.pardon_record = None
    with pytest.raises(ValueError, match="after the final transition"):
        engine.grant_pardon(holder_id="p03", day=10)
    assert engine.player_agents["p04"].pardon_calls == []


@pytest.mark.asyncio
async def test_uk_s3_round_table_never_offers_a_pardon(monkeypatch) -> None:
    engine = _nb_engine(ruleset_id="uk_s3", traitors=3, day=3, scripts={"p05": {"pardon": True}})
    state = engine.game_state
    state.pardon_record = {"holder_id": "p05", "day": 3, "status": "granted"}  # forged
    await _roundtable(engine, monkeypatch, "p00")
    assert not state.get_player("p00").alive
    assert "p00" in state.publicly_revealed_role_ids
    assert engine.player_agents["p05"].pardon_calls == []
    assert state.pardon_record["status"] == "granted"


# --- full scripted us_s5_new_blood game -------------------------------------------


@pytest.mark.asyncio
async def test_full_scripted_new_blood_game(tmp_path, monkeypatch) -> None:
    import src.traitorsim.core.game_engine_async as engine_module

    def forbidden(*a, **k):
        raise AssertionError("no provider/agent backend may be created")

    monkeypatch.setattr(engine_module, "create_player_backend", forbidden)
    # Shields off: random mission shields would otherwise decide whether a
    # murder or a banishment reaches the entry count.
    # Policy off: this fixed script predates the R3 director recruitment
    # policy (covered in tests/test_director_recruitment_policy_r3.py).
    config = GameConfig.from_ruleset(
        NB,
        voice_mode="disabled",
        max_days=25,
        enable_shields=False,
        director_recruitment_policy=False,
    )
    bus = EventBus(session_id="p4f_full", base_dir=tmp_path / "bus")
    engine = GameEngineAsync(config, event_bus=bus)
    state = _state(count=22, traitors=2, day=1)
    engine.game_state = state
    engine.gm = QuietGM()
    PARDON_DAY = 3

    def policy(voter, ballot):
        allowed = ballot["allowed_target_ids"]
        if state.day == PARDON_DAY and "p02" in allowed:
            return "p02"  # the vote falls on the cloaked Accomplice; she is pardoned
        if "p00" in allowed:
            return "p00"  # banish an original Traitor at the first Round Table
        others = [pid for pid in allowed if pid not in ("p01", "p02", "p21")]
        return max(others or allowed)

    engine.player_agents = {
        p.id: NBAgent(
            p,
            vote_policy=policy,
            recruit=True if p.id == "p02" else None,
            murder=["p03"] if p.id in ("p00", "p01") else (),
            pardon=True if p.id == "p21" else None,
        )
        for p in state.players
    }
    engine.schedule_recruitment_directive(
        night=1, mode=TRIAL, target_player_id="p02", second_target_player_id="p03"
    )
    engine.grant_pardon(holder_id="p21", day=PARDON_DAY)
    result = await engine.run_game_async()

    # Night one: Accomplice trial, p02 cloaked, p03 murdered.
    trial = state.murder_decision_history[0]
    assert trial["day"] == 1 and trial["mode"] == TRIAL
    assert trial["recruit_target_id"] == "p02" and trial["selected_target_id"] == "p03"
    assert state.get_player("p02").was_recruited and state.get_player("p02").role is Role.TRAITOR
    assert state.murdered_players[0] == "P03"
    # Day three: the pardon undid p02's banishment; nobody left that day.
    assert state.pardon_record["status"] == "used" and state.pardon_record["pardoned_player_id"] == "p02"
    assert "p02" not in state.publicly_revealed_role_ids
    records = bus.read_canonical()
    days_banished = [r["day"] for r in records if r["type"] == "player_banished"]
    assert PARDON_DAY not in days_banished
    assert PARDON_DAY in [r["day"] for r in records if r["type"] == "vote_completed"]
    # Bonus: only the revealed pre-finale Traitor banishment (p00).
    assert [r["player_id"] for r in state.prize_adjustment_history] == ["p00"]
    assert state.prize_adjustment_history[0]["applied"] == BONUS
    # Reveal stop: the last Round Table banishment is silent; the fire opens at five.
    banished = [r["public_payload"] for r in records if r["type"] == "player_banished"]
    assert banished[0]["player_id"] == "p00" and banished[0]["role"] == "traitor"
    assert all(b["role_revealed"] is True for b in banished[:-1])
    assert banished[-1]["role_revealed"] is False and "role" not in banished[-1]
    transition = state.no_murder_final_transition
    assert transition.target_roster == 5 and transition.target_match is True
    assert transition.transition_reason == "roster_reached_finale_entry_count"
    assert len(state.finale.initial_roster_ids) == 5
    assert {"p01", "p02"} <= set(state.finale.initial_roster_ids)
    assert state.finale.status is FinaleStatus.ENDED
    assert result == "TRAITOR"
    assert state.prize_award["currency"] == "USD"
    assert state.prize_award["recipient_ids"] == ["p01", "p02"]
    assert any(r["type"] == "game_ended" for r in records)
    # Hidden roles: the Accomplice never reaches a Faithful or public view.
    for record in records:
        if record["type"] == "game_ended":
            break
        knowledge = record["knowledge"]
        public = project_knowledge(knowledge, mode="public")
        assert {i["id"]: i["role_visible"] for i in public["roster"]}["p02"] is None
        faithful = next(
            i["id"]
            for i in knowledge["roster"]
            if i["role"] == "faithful" and i["alive"] and i["id"] != "p02"
        )
        view = project_knowledge(knowledge, mode="contestant", viewer_id=faithful)
        assert {i["id"]: i["role_visible"] for i in view["roster"]}["p02"] is None
    public_text = json.dumps([r["public_payload"] for r in records])
    for secret in SECRETS:
        assert secret not in public_text

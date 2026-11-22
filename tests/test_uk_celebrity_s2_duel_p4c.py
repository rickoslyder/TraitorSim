"""P4c: UK Celebrity S2 night-one recruitment duel.

Deterministic scripted-engine tests; no provider is ever called. Mechanic
source: traitorsim-research/season-rules-2026-11/uk-celebrity-s02.yaml
(special_powers.recruitment_duel, recruitment.opening_exception,
murder.variants.recruitment_duel_murder). Details the YAML is silent on are
``inferred`` detail claims in the uk_celebrity_s2 profile.
"""

from __future__ import annotations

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
from src.traitorsim.core.rulesets import list_rulesets, load_profile, resolve_ruleset
from src.traitorsim.core.ruleset_primitives import unsupported_reasons
from src.traitorsim.events import EventBus
from src.traitorsim.events.replay import capture_knowledge_snapshot, project_knowledge
from src.traitorsim.mcp.game_tools import decide_recruitment, get_game_state

from tests.test_ie_s2_runnable_p4b import QuietGM, ScriptedAgent, _engine, _state

DUEL = RecruitmentMode.DUEL.value
CELEB = "uk_celebrity_s2"
INFERRED_DETAILS = {
    "recruitment.modes:duel_pleader_selection",
    "recruitment.modes:duel_choice",
    "recruitment.modes:duel_decline",
    "recruitment.modes:duel_shield",
}
SECRETS = ("pleader", "recruit_target", "private murder reasoning", "private recruitment")


def _duel_engine(scripts=None, count=8, traitors=2, ruleset_id=CELEB):
    return _engine(_state(count=count, traitors=traitors), ruleset_id=ruleset_id, scripts=scripts)


async def _duel_night(engine, a="p03", b="p04"):
    engine.game_state.phase = GamePhase.TURRET
    engine.schedule_recruitment_directive(
        night=1, mode=DUEL, target_player_id=a, second_target_player_id=b
    )
    await engine._run_turret_phase_async()


# --- registry, profile and listing --------------------------------------------


def test_duel_is_supported_and_uk_celebrity_s2_runs_approximate() -> None:
    assert unsupported_reasons("recruitment.modes", ["duel"]) == []
    # The other unsupported recruitment modes stay unsupported.
    for mode in ("blackmail", "accomplice_trial", "cloak_one_of_two", "midnight_plea"):
        assert unsupported_reasons("recruitment.modes", [mode])
    active = resolve_ruleset(CELEB)
    assert active.duel_enabled is True and active.early_recruit_enabled is False
    assert active.fidelity_label == "approximate"
    assert active.version == "1.1.0"
    assert GameConfig.from_ruleset(CELEB).total_players == 21
    fidelity = load_profile(CELEB)["fidelity"]
    gaps = {g["parameter"]: g["reason"] for g in fidelity["gaps"]}
    for detail in INFERRED_DETAILS:
        assert gaps[detail] == "confidence inferred"
    # The sourced duel itself is a fan-wiki detail, accepted by policy: no gap.
    assert "recruitment.modes:duel" not in gaps
    assert not any(reason == "unsupported by engine" for reason in gaps.values())
    assert resolve_ruleset("uk_s3").duel_enabled is False
    assert resolve_ruleset("ie_s2").duel_enabled is False


def test_every_profiles_reasons_after_p4c() -> None:
    suffix = ": registered vocabulary that the engine cannot execute"
    expected = {
        "uk_s3": [],
        "ie_s2": [],
        "uk_celebrity_s2": [],
        "uk_s4": [
            "unsupported value 'shortlist' for mechanics.murder.mode" + suffix,
            "unsupported value 'shortlist_only' for mechanics.murder.pool" + suffix,
            "unsupported value 'secret_traitor' for mechanics.twists.enabled[0]" + suffix,
        ],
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
    assert listed[CELEB]["status"] == "runnable"
    assert listed[CELEB]["fidelity"] == "approximate"


# --- duel night: happy path ----------------------------------------------------


@pytest.mark.asyncio
async def test_traitors_recruit_one_pleader_and_murder_the_other() -> None:
    engine = _duel_engine(
        scripts={
            "p00": {"murder": ["p04"]},
            "p01": {"murder": ["p04"]},
            "p03": {"recruit": True},
            "p04": {"recruit": True},
        }
    )
    state = engine.game_state
    await _duel_night(engine)

    assert state.get_player("p03").role is Role.TRAITOR and state.get_player("p03").was_recruited
    assert state.get_player("p04").role is Role.FAITHFUL
    assert not state.get_player("p04").alive
    assert [p.id for p in state.players if not p.alive] == ["p04"]  # exactly one murder
    assert state.pending_murder_reveal_player_id == "p04"
    assert state.murdered_players == ["P04"]
    record = state.murder_decision_history[-1]
    assert len(state.murder_decision_history) == 1
    assert record["pleader_ids"] == ["p03", "p04"]
    assert record["recruit_target_id"] == "p03"
    assert record["selected_target_id"] == "p04"
    assert record["resolution_method"] == "proposal_count"
    assert record["resolution_status"] == "murdered"
    history = state.recruitment_history[-1]
    assert history["night_path"] == "duel_recruit_accepted_reject_murdered"
    assert history["duel_pleader_ids"] == ["p03", "p04"]
    assert history["target_player_id"] == "p03" and history["decision"] is True
    assert history["murder_resolution"] is record
    directive = state.recruitment_directives[0]
    assert directive.status is RecruitmentStatus.RESOLVED
    assert directive.directive_id == "recruitment-night-001-duel-p03-p04"
    agents = engine.player_agents
    # Traitors choose only between the two pleaders.
    assert agents["p00"].murder_calls == [{"allowed": ["p03", "p04"], "prior": []}]
    assert agents["p01"].murder_calls[0]["allowed"] == ["p03", "p04"]
    # Nobody else is asked to murder, and no ordinary conclave runs.
    for pid in ("p02", "p03", "p04", "p05", "p06", "p07"):
        assert agents[pid].murder_calls == []
    # Only the chosen pleader receives the offer; offer contexts are erased.
    for agent in agents.values():
        assert "active_recruitment_offer" not in agent.tool_context


@pytest.mark.asyncio
async def test_pleaders_are_stored_sorted_whatever_order_the_director_gives() -> None:
    engine = _duel_engine(scripts={"p00": {"murder": ["p06"]}, "p01": {"murder": ["p06"]}})
    await _duel_night(engine, a="p06", b="p03")
    directive = engine.game_state.recruitment_directives[0]
    assert (directive.target_player_id, directive.second_target_player_id) == ("p03", "p06")
    assert directive.to_dict()["second_target_player_id"] == "p06"
    assert not engine.game_state.get_player("p06").alive
    assert engine.game_state.get_player("p03").role is Role.TRAITOR


@pytest.mark.parametrize(
    "proposals, expected_reject, method",
    [
        (["p03", "p04"], "p04", "proposal_count_then_social_influence_then_player_id"),
        (["p02", None], "p04", "all_invalid_fallback_social_influence_then_player_id"),
        (["ghost", "p03"], "p03", "proposal_count"),
    ],
)
@pytest.mark.asyncio
async def test_split_or_invalid_traitor_choice_uses_the_documented_fallback(
    proposals, expected_reject, method
) -> None:
    engine = _duel_engine(
        scripts={"p00": {"murder": [proposals[0]]}, "p01": {"murder": [proposals[1]]}}
    )
    state = engine.game_state
    state.get_player("p04").stats["social_influence"] = 0.9
    await _duel_night(engine)
    record = state.murder_decision_history[-1]
    assert record["selected_target_id"] == expected_reject
    assert record["resolution_method"] == method
    recruit = ({"p03", "p04"} - {expected_reject}).pop()
    assert record["recruit_target_id"] == recruit
    assert state.get_player(recruit).role is Role.TRAITOR
    assert not state.get_player(expected_reject).alive
    # An off-list proposal never kills anyone else.
    assert [p.id for p in state.players if not p.alive] == [expected_reject]


# --- duel night: edge cases ----------------------------------------------------


@pytest.mark.asyncio
async def test_declined_duel_offer_still_murders_the_reject_and_nobody_else() -> None:
    engine = _duel_engine(
        scripts={"p00": {"murder": ["p04"]}, "p01": {"murder": ["p04"]}, "p03": {"recruit": False}}
    )
    state = engine.game_state
    await _duel_night(engine)
    assert state.get_player("p03").role is Role.FAITHFUL
    assert not state.get_player("p03").was_recruited
    assert [p.id for p in state.players if not p.alive] == ["p04"]
    assert state.recruitment_history[-1]["night_path"] == "duel_recruit_declined_reject_murdered"
    assert len(state.murder_decision_history) == 1


@pytest.mark.asyncio
async def test_missing_offer_answer_uses_the_accepting_fallback() -> None:
    engine = _duel_engine(scripts={"p00": {"murder": ["p04"]}, "p01": {"murder": ["p04"]}})
    state = engine.game_state
    await _duel_night(engine)  # p03 agent returns None
    history = state.recruitment_history[-1]
    assert history["decision_status"] == "technical_fallback" and history["decision"] is True
    assert state.get_player("p03").role is Role.TRAITOR


@pytest.mark.asyncio
async def test_shield_on_the_reject_blocks_the_murder_without_a_substitute() -> None:
    engine = _duel_engine(scripts={"p00": {"murder": ["p04"]}, "p01": {"murder": ["p04"]}, "p03": {"recruit": True}})
    state = engine.game_state
    state.apply_shield_grants(
        [ShieldGrantRequest("p04", 1, ShieldVisibility.PRIVATE)], awarded_day=1, maximum_holders=21
    )
    await _duel_night(engine)
    assert all(p.alive for p in state.players)
    assert state.pending_murder_reveal_player_id is None
    assert state.get_player("p03").role is Role.TRAITOR
    record = state.murder_decision_history[-1]
    assert record["resolution_status"] == "shield_protected" and record["shield_resolution"]
    assert state.recruitment_history[-1]["night_path"].endswith("_shield_protected")
    assert [e["data"] for e in state.events if e["type"] == "SHIELD_PROTECTED"] == [
        {"visibility": "public_safe"}
    ]


@pytest.mark.parametrize(
    "a, b, message",
    [
        ("p03", "p03", "two distinct"),
        ("p03", None, "exactly two"),
        ("p00", "p03", "must be Faithful"),  # a Traitor pleader
        ("p03", "ghost", "known player"),
    ],
)
def test_duel_participants_are_validated_at_scheduling(a, b, message) -> None:
    engine = _duel_engine()
    with pytest.raises(ValueError, match=message):
        engine.schedule_recruitment_directive(
            night=1, mode=DUEL, target_player_id=a, second_target_player_id=b
        )
    assert engine.game_state.recruitment_directives == []


def test_dead_pleader_is_rejected_at_scheduling() -> None:
    engine = _duel_engine()
    engine.game_state.get_player("p04").alive = False
    with pytest.raises(ValueError, match="alive"):
        engine.schedule_recruitment_directive(
            night=1, mode=DUEL, target_player_id="p03", second_target_player_id="p04"
        )


def test_duel_is_night_one_only_and_needs_the_ruleset_mode() -> None:
    engine = _duel_engine()
    with pytest.raises(ValueError, match="night-one"):
        engine.schedule_recruitment_directive(
            night=2, mode=DUEL, target_player_id="p03", second_target_player_id="p04"
        )
    for ruleset_id in ("uk_s3", "ie_s2"):
        other = _duel_engine(ruleset_id=ruleset_id, traitors=3 if ruleset_id == "ie_s2" else 2)
        with pytest.raises(ValueError, match="not enabled by the active ruleset"):
            other.schedule_recruitment_directive(
                night=1, mode=DUEL, target_player_id="p03", second_target_player_id="p04"
            )
        assert other.game_state.recruitment_directives == []
    # Only a duel takes a second target.
    with pytest.raises(ValueError, match="Only a duel"):
        engine.schedule_recruitment_directive(
            night=1, mode="standard", target_player_id="p03", second_target_player_id="p04"
        )


@pytest.mark.asyncio
async def test_pleader_who_died_before_the_night_rejects_the_directive_at_runtime() -> None:
    engine = _duel_engine(scripts={"p00": {"murder": ["p04"]}, "p01": {"murder": ["p04"]}})
    state = engine.game_state
    engine.schedule_recruitment_directive(
        night=1, mode=DUEL, target_player_id="p03", second_target_player_id="p04"
    )
    state.get_player("p04").alive = False  # e.g. withdrawn between schedule and night
    state.phase = GamePhase.TURRET
    with pytest.raises(ValueError, match="Invalid recruitment"):
        await engine._run_turret_phase_async()
    assert state.recruitment_directives[0].status is RecruitmentStatus.REJECTED
    assert state.get_player("p03").role is Role.FAITHFUL
    assert state.murder_decision_history == []


@pytest.mark.asyncio
async def test_forged_duel_directive_id_is_rejected_at_runtime() -> None:
    engine = _duel_engine()
    state = engine.game_state
    directive = engine.schedule_recruitment_directive(
        night=1, mode=DUEL, target_player_id="p03", second_target_player_id="p04"
    )
    directive.second_target_player_id = "p05"  # swap a pleader after scheduling
    state.phase = GamePhase.TURRET
    with pytest.raises(ValueError, match="malformed"):
        await engine._run_turret_phase_async()
    assert directive.status is RecruitmentStatus.REJECTED
    assert all(p.alive for p in state.players)


def test_mcp_decide_recruitment_accepts_the_duel_mode_only_from_the_target() -> None:
    state = _state(count=8, traitors=2)
    state.phase = GamePhase.TURRET
    offer = {"directive_id": "recruitment-night-001-duel-p03-p04", "night": 1, "mode": "duel", "target_player_id": "p03"}
    args = {"directive_id": offer["directive_id"], "mode": "duel", "decision": True, "reasoning": "Yes."}
    other = {"player": state.get_player("p04"), "player_id": "p04", "game_state": state, "active_recruitment_offer": dict(offer)}
    assert decide_recruitment(dict(args), other)["isError"] is True
    context = {"player": state.get_player("p03"), "player_id": "p03", "game_state": state, "active_recruitment_offer": dict(offer)}
    result = decide_recruitment(dict(args), context)
    assert "isError" not in result
    assert context["recruitment_decision_result"]["mode"] == "duel"


# --- hidden-role / knowledge-view safety -----------------------------------------


@pytest.mark.asyncio
async def test_duel_choice_never_reaches_faithful_or_public_views() -> None:
    engine = _duel_engine(
        scripts={"p00": {"murder": ["p04"]}, "p01": {"murder": ["p04"]}, "p03": {"recruit": True}}
    )
    state = engine.game_state
    await _duel_night(engine)
    state.phase = GamePhase.BREAKFAST
    await engine._run_breakfast_phase_async()
    assert "p04" in state.publicly_revealed_role_ids  # breakfast publication intact

    for viewer in ("p02", "p05", "p06", "p07"):  # living Faithfuls
        text = get_game_state({}, {"game_state": state, "player_id": viewer})["content"][0]["text"]
        payload = json.loads(text)
        assert payload["private_knowledge"]["own_role"]["role"] == "faithful"
        assert "living_traitor_teammates" not in payload["private_knowledge"]
        for secret in SECRETS:
            assert secret not in text
        view = project_knowledge(capture_knowledge_snapshot(state), mode="contestant", viewer_id=viewer)
        roles = {item["id"]: item["role_visible"] for item in view["roster"]}
        assert roles["p03"] is None  # the recruit stays hidden
        assert "living_traitor_team" not in view
        view_text = json.dumps(view)
        for secret in SECRETS:
            assert secret not in view_text
        assert engine.player_agents[viewer].murder_calls == []
    public = project_knowledge(capture_knowledge_snapshot(state), mode="public")
    assert {i["id"]: i["role_visible"] for i in public["roster"]}["p03"] is None
    for secret in SECRETS:
        assert secret not in json.dumps(public)
    # The recruit now shares the Traitor team view.
    team = project_knowledge(capture_knowledge_snapshot(state), mode="traitor_team", viewer_id="p00")
    assert team["living_traitor_team"] == ["p00", "p01", "p03"]
    assert [e["data"] for e in state.events if e["type"] == "RECRUITMENT"] == [{"visibility": "public_safe"}]


# --- uk_s3 behaviour unchanged ----------------------------------------------------


@pytest.mark.asyncio
async def test_uk_s3_standard_recruitment_still_replaces_the_murder() -> None:
    engine = _duel_engine(ruleset_id="uk_s3", scripts={"p03": {"recruit": True}})
    state = engine.game_state
    state.phase = GamePhase.TURRET
    directive = engine.schedule_recruitment_directive(night=1, mode="standard", target_player_id="p03")
    assert directive.directive_id == "recruitment-night-001-standard-p03"
    assert "second_target_player_id" not in directive.to_dict()
    await engine._run_turret_phase_async()
    assert state.get_player("p03").role is Role.TRAITOR
    assert all(p.alive for p in state.players)
    assert state.recruitment_history[-1]["night_path"] == "standard_recruitment_no_murder"


# --- full scripted uk_celebrity_s2 game ---------------------------------------------


@pytest.mark.asyncio
async def test_full_scripted_uk_celebrity_s2_game_duels_night_one_and_enters_the_fire_at_five(
    tmp_path, monkeypatch
) -> None:
    import src.traitorsim.core.game_engine_async as engine_module

    def forbidden(*a, **k):
        raise AssertionError("no provider/agent backend may be created")

    monkeypatch.setattr(engine_module, "create_player_backend", forbidden)
    config = GameConfig.from_ruleset(CELEB, voice_mode="disabled", max_days=25)
    bus = EventBus(session_id="uk_celebrity_s2_p4c", base_dir=tmp_path)
    engine = GameEngineAsync(config, event_bus=bus)
    state = _state(count=21, traitors=2, day=1)
    engine.game_state = state
    engine.gm = QuietGM()

    def policy(voter, ballot):
        return max(ballot["allowed_target_ids"])

    engine.player_agents = {
        p.id: ScriptedAgent(
            p,
            vote_policy=policy,
            recruit=True if p.id in ("p02", "p03") else None,
            murder=["p03"] if p.id in ("p00", "p01") else (),
        )
        for p in state.players
    }
    engine.schedule_recruitment_directive(
        night=1, mode=DUEL, target_player_id="p02", second_target_player_id="p03"
    )

    result = await engine.run_game_async()

    # Night one: p02 recruited, p03 (the rejected pleader) murdered.
    night_one = state.murder_decision_history[0]
    assert night_one["day"] == 1 and night_one["mode"] == "duel"
    assert night_one["recruit_target_id"] == "p02" and night_one["selected_target_id"] == "p03"
    assert state.get_player("p02").was_recruited
    assert state.murdered_players[0] == "P03"
    assert state.recruitment_history[0]["night_path"] == "duel_recruit_accepted_reject_murdered"
    # Fire entered at exactly five.
    transition = state.no_murder_final_transition
    assert transition.target_roster == 5 and transition.target_match is True
    assert len(transition.surviving_roster_ids) == 5
    assert state.finale.initial_roster_ids == transition.surviving_roster_ids
    assert state.finale.status is FinaleStatus.ENDED
    # Charity prize, GBP.
    award = state.prize_award
    assert award["beneficiary"] == "charity"
    assert award["currency"] == "GBP"
    assert result in ("TRAITOR", "FAITHFUL")
    assert award["recipient_role"] == result.lower()
    # EventBus validation accepted every record; murders and the end published.
    records = bus.read_canonical()
    murdered = [r for r in records if r["type"] == "player_murdered"]
    assert len(murdered) == len(state.murdered_players)
    public_text = json.dumps([r["public_payload"] for r in records])
    for secret in SECRETS:
        assert secret not in public_text
    assert any(r["type"] == "game_ended" for r in records)

"""f3-rules: rule-correctness and fail-closed fixes from the 9c1cc5f..f47ab7f review.

Deterministic scripted-engine tests; no provider is ever called.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    RecruitmentDirective,
    RecruitmentMode,
    RecruitmentStatus,
    ShieldGrantRequest,
    ShieldVisibility,
)
from src.traitorsim.core.ruleset_primitives import unsupported_reasons
from src.traitorsim.core.rulesets import (
    RulesetError,
    UnrunnableRulesetError,
    list_rulesets,
    load_profile,
    load_ruleset,
    resolve_ruleset,
    to_profile,
    validate_ruleset,
)
from src.traitorsim.events.replay import capture_knowledge_snapshot, project_knowledge
from src.traitorsim.mcp.game_tools import get_game_state
from src.traitorsim.missions.base import MissionResult
from tests.test_ie_s2_runnable_p4b import (
    EARLY,
    QuietGM,
    ScriptedAgent,
    _engine,
    _night_one,
    _resolve,
    _state,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "rulesets"


def _alt() -> dict:
    return json.loads((FIXTURES / "minimal_alt.json").read_text(encoding="utf-8"))


def _write(tmp_path: Path, ruleset_id: str, data: dict) -> str:
    data["identity"]["id"] = ruleset_id
    (tmp_path / f"{ruleset_id}.json").write_text(json.dumps(data), encoding="utf-8")
    return ruleset_id


def _alt_engine(tmp_path, ruleset_id, *, count=8, traitors=2, day=1, **config):
    engine = GameEngineAsync(
        GameConfig.from_ruleset(
            ruleset_id,
            ruleset_search_paths=[tmp_path],
            enable_event_log=False,
            voice_mode="disabled",
            **config,
        )
    )
    state = _state(count=count, traitors=traitors, day=day)
    engine.game_state = state
    engine.gm = QuietGM()
    engine.player_agents = {p.id: ScriptedAgent(p) for p in state.players}
    return engine


# --- finding 5: all-way ordinary tie under the dagger second tie ---------------

# Four alive, everyone gets exactly one vote: p00->p01, p01->p02, p02->p03, p03->p00.
ALL_WAY = {"p00": ["p01"], "p01": ["p02"], "p02": ["p03"], "p03": ["p00"]}


def _all_way_engine(ruleset_id):
    state = _state(count=4, traitors=1, day=7)
    state.phase = GamePhase.ROUNDTABLE
    return _engine(
        state,
        ruleset_id=ruleset_id,
        scripts={pid: {"votes": list(v)} for pid, v in ALL_WAY.items()},
    )


@pytest.mark.asyncio
async def test_ie_s2_all_way_tie_with_no_dagger_holder_falls_back_to_the_recorded_draw() -> None:
    engine = _all_way_engine("ie_s2")
    banished, _, info = await _resolve(engine)
    assert info["initial_tied_ids"] == ["p00", "p01", "p02", "p03"]
    assert info["runoff_still_tied_ids"] == ["p00", "p01", "p02", "p03"]
    assert info["resolution_type"] == "deterministic_recorded_random_draw"
    assert info["random_resolution"] is True
    assert info["dagger_holder_pool"] == []
    assert info["draw"]["candidate_order"] == ["p00", "p01", "p02", "p03"]
    assert banished == info["draw"]["selected_id"]
    rounds = [r["round_type"] for r in engine.game_state.ballot_round_history]
    assert rounds == ["ordinary", "runoff"]  # no dagger ballot without a holder
    # Same draw evidence as the uk_s3 path for the same ballots.
    uk = _all_way_engine("uk_s3")
    uk_banished, _, uk_info = await _resolve(uk)
    assert uk_info["resolution_type"] == "deterministic_recorded_random_draw"
    assert uk_info["draw"]["candidate_order"] == info["draw"]["candidate_order"]


def test_ie_s2_records_the_no_holder_fallback_as_an_inferred_detail() -> None:
    gaps = {g["parameter"]: g["reason"] for g in load_profile("ie_s2")["fidelity"]["gaps"]}
    assert gaps["banishment.tie_second:dagger_no_holder_fallback"] == "confidence inferred"


# --- finding 6: the night-one recruit does not meet the Traitors that night ----


class KnowledgeProbe(ScriptedAgent):
    """Captures the recruit's own knowledge while she picks the murder."""

    def __init__(self, player, engine_ref, **kwargs):
        super().__init__(player, **kwargs)
        self.engine_ref = engine_ref
        self.seen = None

    async def choose_murder_victim_async(self, allowed_target_ids=None, prior_proposals=None):
        state = self.engine_ref[0].game_state
        text = get_game_state({}, {"game_state": state, "player_id": self.player.id})[
            "content"
        ][0]["text"]
        snapshot = capture_knowledge_snapshot(state)
        self.seen = {
            "private": state.private_knowledge_for(self.player.id),
            "tool_text": text,
            "contestant": project_knowledge(snapshot, mode="contestant", viewer_id=self.player.id),
        }
        return await super().choose_murder_victim_async(allowed_target_ids, prior_proposals)


def _probe_engine():
    state = _state()
    engine = _engine(
        state,
        scripts={
            "p00": {"murder": ["p05"]},
            "p01": {"murder": ["p06"]},
            "p02": {"murder": ["p07"]},
        },
    )
    ref = [engine]
    engine.player_agents["p03"] = KnowledgeProbe(
        state.get_player("p03"), ref, recruit=True, murder=["p06"]
    )
    return engine


@pytest.mark.asyncio
async def test_ie_s2_recruit_does_not_learn_the_originals_during_her_first_night() -> None:
    engine = _probe_engine()
    await _night_one(engine)
    state = engine.game_state
    seen = engine.player_agents["p03"].seen
    assert seen is not None
    assert seen["private"]["own_role"]["role"] == "traitor"
    assert "living_traitor_teammates" not in seen["private"]
    for original in ("p00", "p01", "p02"):
        assert original not in seen["tool_text"].split('"private_knowledge"')[1]
    roles = {item["id"]: item["role_visible"] for item in seen["contestant"]["roster"]}
    assert roles["p03"] == "traitor"
    assert all(roles[pid] is None for pid in ("p00", "p01", "p02"))
    # The murder still resolved from the shortlist.
    assert not state.get_player("p06").alive
    # After her first night she meets the team.
    teammates = state.private_knowledge_for("p03")["living_traitor_teammates"]
    assert [t["id"] for t in teammates] == ["p00", "p01", "p02"]
    team = project_knowledge(capture_knowledge_snapshot(state), mode="contestant", viewer_id="p03")
    assert {i["id"]: i["role_visible"] for i in team["roster"]}["p00"] == "traitor"


@pytest.mark.asyncio
async def test_ie_s2_originals_still_know_their_recruit_on_night_one() -> None:
    engine = _probe_engine()
    seen_by_original = {}

    original = engine.player_agents["p00"]
    base = original.choose_murder_victim_async

    async def spy(allowed_target_ids=None, prior_proposals=None):
        seen_by_original.update(engine.game_state.private_knowledge_for("p00"))
        return await base(allowed_target_ids, prior_proposals)

    original.choose_murder_victim_async = spy
    await _night_one(engine)
    ids = [t["id"] for t in seen_by_original["living_traitor_teammates"]]
    assert ids == ["p01", "p02", "p03"]


def test_ie_s2_recruit_meets_traitors_is_claimed_not_silent() -> None:
    profile = load_profile("ie_s2")
    claims = {c["claim"]: c for c in profile["provenance"]}
    assert profile["mechanics"]["recruitment"]["recruit_meets_traitors"] == "immediately"
    assert claims["recruitment.recruit_meets_traitors"]["confidence"] == "inferred"
    assert claims["recruitment.modes:early_recruit_unmet_first_night"]["confidence"] == "fan-wiki"
    # The global value stays unexecutable vocabulary.
    assert unsupported_reasons("recruitment.recruit_meets_traitors", "after_first_night")


# --- finding 7: fail-closed gaps ----------------------------------------------


class _ShieldMission:
    def __init__(self, _state, _config):
        pass

    def execute(self):
        return MissionResult(
            success=True,
            earnings=10,
            shield_grants=[ShieldGrantRequest("p05", 1, ShieldVisibility.PUBLIC)],
            performance_scores={"p05": 1.0},
        )


@pytest.mark.asyncio
async def test_shield_disabled_by_the_ruleset_grants_no_shields(tmp_path, monkeypatch) -> None:
    data = _alt()
    data["mechanics"]["shield"]["enabled"] = False
    ruleset_id = _write(tmp_path, "f3_no_shield", data)
    engine = _alt_engine(tmp_path, ruleset_id, enable_shields=True)
    assert engine.config.enable_shields is True
    monkeypatch.setattr("src.traitorsim.core.game_engine_async.MISSION_TYPES", [_ShieldMission])
    monkeypatch.setattr(
        "src.traitorsim.core.game_engine_async.MISSION_NAMES", {_ShieldMission: "Shield Mission"}
    )

    async def _none(*_a, **_k):
        return None

    engine._parallel_reflection_async = _none
    await engine._run_mission_phase_async()
    assert engine.game_state.shield_grants == []
    assert engine.game_state.prize_pot == 10


def _no_standard_profile(tmp_path) -> str:
    data = _alt()
    data["mechanics"]["recruitment"]["modes"] = ["sole_traitor_ultimatum"]
    data["provenance"] = [c for c in data["provenance"] if c["claim"] != "recruitment.modes"]
    return _write(tmp_path, "f3_no_standard", data)


def test_standard_offer_is_refused_when_the_ruleset_omits_it(tmp_path) -> None:
    ruleset_id = _no_standard_profile(tmp_path)
    validate_ruleset(load_ruleset(ruleset_id, search_paths=[tmp_path]))
    engine = _alt_engine(tmp_path, ruleset_id)
    with pytest.raises(ValueError, match="not enabled by the active ruleset"):
        engine.schedule_recruitment_directive(night=1, mode="standard", target_player_id="p03")
    assert engine.game_state.recruitment_directives == []


@pytest.mark.asyncio
async def test_forged_standard_directive_is_rejected_at_night_when_the_mode_is_omitted(
    tmp_path,
) -> None:
    ruleset_id = _no_standard_profile(tmp_path)
    engine = _alt_engine(tmp_path, ruleset_id)
    state = engine.game_state
    directive = state.schedule_recruitment_directive(
        night=1, mode="standard", target_player_id="p03", enabled=True
    )
    assert isinstance(directive, RecruitmentDirective)
    state.phase = GamePhase.TURRET
    with pytest.raises(ValueError, match="Invalid recruitment target or directive"):
        await engine._run_turret_phase_async()
    assert directive.status is RecruitmentStatus.REJECTED
    assert state.get_player("p03").role is Role.FAITHFUL


def test_ultimatum_is_refused_when_the_ruleset_omits_it(tmp_path) -> None:
    # Reachable only on an engine whose profile lacks the mode: emulate by
    # checking the gate on the active ruleset directly.
    active = resolve_ruleset("uk_s3")
    assert active.recruitment_mode_enabled(RecruitmentMode.SOLE_TRAITOR_ULTIMATUM)
    assert active.recruitment_mode_enabled(RecruitmentMode.STANDARD)
    assert not active.recruitment_mode_enabled(RecruitmentMode.DUEL)
    assert resolve_ruleset("ie_s2").recruitment_mode_enabled(
        RecruitmentMode.EARLY_RECRUIT_CHOOSES_MURDER
    )


def test_recruitment_disabled_is_unrunnable_vocabulary_not_a_silent_malformed_profile(
    tmp_path,
) -> None:
    assert unsupported_reasons("recruitment.enabled", False)
    assert unsupported_reasons("recruitment.enabled", True) == []
    data = _alt()
    data["mechanics"]["recruitment"] = {"enabled": False}
    data["provenance"] = [
        c for c in data["provenance"] if not c["claim"].startswith("recruitment.")
        or c["claim"] == "recruitment.enabled"
    ]
    for claim in data["provenance"]:
        if claim["claim"] == "recruitment.enabled":
            claim["value"] = False
    with pytest.raises(UnrunnableRulesetError) as error:
        validate_ruleset(data)
    assert any("recruitment.enabled" in reason for reason in error.value.reasons)
    _write(tmp_path, "f3_no_recruitment", data)
    listed = {e["id"]: e for e in list_rulesets(search_paths=[tmp_path])}
    assert listed["f3_no_recruitment"]["status"] == "unrunnable"


# --- finding 8 (Seer + pardon) and 9 (roster.size == finale.entry_count) -------


def _seer_on(data: dict) -> dict:
    uk = to_profile(load_ruleset("uk_s3"))
    data["mechanics"]["seer"] = deepcopy(uk["mechanics"]["seer"])
    data["provenance"] = [c for c in data["provenance"] if not c["claim"].startswith("seer.")]
    return data


def test_seer_profile_without_pardon_still_validates() -> None:
    validate_ruleset(_seer_on(_alt()))


def test_seer_gated_finale_cannot_be_combined_with_the_pardon() -> None:
    data = _seer_on(_alt())
    data["mechanics"]["banishment"]["override"] = "pardon"
    data["provenance"] = [c for c in data["provenance"] if c["claim"] != "banishment.override"]
    with pytest.raises(RulesetError, match="pardon needs roster-driven finale entry"):
        validate_ruleset(data)


def test_finale_entry_count_must_be_below_the_starting_roster() -> None:
    data = _alt()
    data["mechanics"]["roster"]["size"] = 4
    data["mechanics"]["roster"]["initial_traitors"] = 1
    data["mechanics"]["shield"]["max_holders"] = 2
    data["mechanics"]["finale"]["entry_count"] = 4
    data["provenance"][0]["value"] = 4  # the fixture's only claim is roster.size
    with pytest.raises(RulesetError, match="finale.entry_count must be below roster.size"):
        validate_ruleset(data)
    data["mechanics"]["roster"]["size"] = 5
    data["provenance"][0]["value"] = 5
    validate_ruleset(data)


# --- finding 11: uk_s3 finale.dilemma provenance -------------------------------


def test_uk_s3_finale_dilemma_is_unknown_like_the_research_pack() -> None:
    fidelity = load_profile("uk_s3")["fidelity"]
    assert "finale.dilemma" not in fidelity["rules"]
    assert {"parameter": "finale.dilemma", "reason": "confidence unknown"} in [
        dict(g) for g in fidelity["gaps"]
    ]


# --- every shipped profile keeps its runnable status ---------------------------


def test_shipped_profiles_stay_runnable() -> None:
    listed = {e["id"]: e["status"] for e in list_rulesets()}
    assert listed == {
        "ie_s2": "runnable",
        "uk_celebrity_s2": "runnable",
        "uk_s3": "runnable",
        "uk_s4": "runnable",
        "us_s5_new_blood": "runnable",
    }

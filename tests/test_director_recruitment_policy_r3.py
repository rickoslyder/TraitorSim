"""R3: the inferred director recruitment policy runs in real games.

Profiles with ``recruitment.trigger: director_triggered`` (uk_s4,
uk_celebrity_s2, ie_s2, us_s5_new_blood) previously recruited only when a
test called ``schedule_recruitment_directive``. The host-only policy now
schedules one offer on the night after a revealed Traitor banishment:
``sole_traitor_ultimatum`` when one Traitor is left, ``standard`` otherwise,
each only if the profile lists it. The Traitors nominate the target. See
docs/rulesets.md "Director recruitment policy (R3)".
"""

from __future__ import annotations

import asyncio
import json
from importlib import resources

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    FinaleStatus,
    RecruitmentMode,
    RecruitmentStatus,
)
from src.traitorsim.core.rulesets import resolve_ruleset
from src.traitorsim.events import EventBus
from src.traitorsim.events.replay import capture_knowledge_snapshot, project_knowledge
from src.traitorsim.mcp.game_tools import get_game_state
from tests.test_ie_s2_runnable_p4b import QuietGM, ScriptedAgent, _engine, _state

DIRECTOR_PROFILES = ("uk_s4", "uk_celebrity_s2", "ie_s2", "us_s5_new_blood")
STANDARD = RecruitmentMode.STANDARD
ULTIMATUM = RecruitmentMode.SOLE_TRAITOR_ULTIMATUM


def _stub_roundtable(engine, monkeypatch, banish_id):
    voters = [p.id for p in engine.game_state.alive_players if p.id != banish_id]
    monkeypatch.setattr(
        engine, "_run_public_deliberation_async", lambda: asyncio.sleep(0, result=[])
    )
    monkeypatch.setattr(
        engine,
        "_collect_votes_parallel_async",
        lambda **kw: asyncio.sleep(0, result={v: banish_id for v in voters}),
    )
    monkeypatch.setattr(
        engine,
        "_resolve_vote_tie_async",
        lambda counts, votes: asyncio.sleep(
            0, result=(banish_id, votes, {"revote_triggered": False})
        ),
    )
    monkeypatch.setattr(engine, "_parallel_reflection_async", lambda *a: asyncio.sleep(0))


async def _day(engine, monkeypatch, banish_id):
    """One ordinary Round Table banishing ``banish_id``, then that night's Turret."""
    engine.game_state.phase = GamePhase.ROUNDTABLE
    _stub_roundtable(engine, monkeypatch, banish_id)
    await engine._run_roundtable_phase_async()
    await engine._run_turret_phase_async()


def _policy_engine(ruleset_id, *, traitors, count=10, day=3, scripts=None, **config):
    # D1's sourced-night policies (New Blood's night-3 Accomplice trial, the
    # night-one recruit/duel) are covered in test_director_boundary_policies_d1.
    config.setdefault("director_accomplice_trial_policy", False)
    config.setdefault("director_early_recruit_policy", False)
    config.setdefault("director_duel_policy", False)
    engine = _engine(
        _state(count=count, traitors=traitors, day=day),
        ruleset_id=ruleset_id,
        scripts=scripts,
        **config,
    )
    # UK S4: a real game draws the Secret Traitor at bootstrap.
    engine._ensure_secret_traitor()
    return engine


def _profile_copy(tmp_path, ruleset_id, new_id, modes):
    resource = resources.files("src.traitorsim.rulesets").joinpath(f"{ruleset_id}.json")
    data = json.loads(resource.read_text(encoding="utf-8"))
    data["identity"]["id"] = new_id
    data["mechanics"]["recruitment"]["modes"] = list(modes)
    for claim in data["provenance"]:
        if claim["claim"] == "recruitment.modes":
            claim["value"] = list(modes)
    (tmp_path / f"{new_id}.json").write_text(json.dumps(data), encoding="utf-8")
    return tmp_path


# --- applicability -------------------------------------------------------------


def test_policy_applies_only_to_director_triggered_profiles() -> None:
    for ruleset_id in DIRECTOR_PROFILES:
        assert resolve_ruleset(ruleset_id).director_recruitment_policy_applies is True
    # uk_s3's frozen v1 contract forbids automatic offers after a banishment.
    assert resolve_ruleset("uk_s3").director_recruitment_policy_applies is False
    assert GameConfig().director_recruitment_policy is True


# --- per profile: standard offer after a Traitor banishment --------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("ruleset_id", DIRECTOR_PROFILES)
async def test_traitor_banishment_schedules_a_standard_offer_that_night(
    ruleset_id, monkeypatch
) -> None:
    # Three Traitors; p00 is banished, two remain. The Traitors nominate p05.
    scripts = {pid: {"murder": ["p05"]} for pid in ("p01", "p02")}
    scripts["p05"] = {"recruit": True}
    engine = _policy_engine(ruleset_id, traitors=3, scripts=scripts)
    state = engine.game_state

    await _day(engine, monkeypatch, "p00")

    assert len(state.recruitment_directives) == 1
    directive = state.recruitment_directives[0]
    assert directive.night == 3 and directive.mode is STANDARD
    assert directive.target_player_id == "p05"
    assert directive.status is RecruitmentStatus.RESOLVED
    assert state.get_player("p05").role is Role.TRAITOR
    assert state.recruitment_history[-1]["night_path"] == "standard_recruitment_no_murder"
    record = state.director_recruitment_policy_history[-1]
    assert record["status"] == "scheduled" and record["mode"] == "standard"
    assert record["directive_id"] == directive.directive_id
    assert record["target_player_id"] == "p05"
    # Standard recruitment replaces the murder: nobody died tonight.
    assert state.murdered_players == []
    if state.concealed_traitor_ids:
        # UK S4: the concealed Secret Traitor alone nominates (no subtraction
        # leak to the regulars).
        assert record["nominator_ids"] == list(state.concealed_traitor_ids)
    else:
        assert record["nominator_ids"] == ["p01", "p02"]
        assert record["resolution_method"] == "nomination_count"
    # Nominators were told this conclave is a recruitment, then it was erased.
    for agent in engine.player_agents.values():
        assert "conclave_purpose" not in agent.tool_context


@pytest.mark.asyncio
@pytest.mark.parametrize("ruleset_id", DIRECTOR_PROFILES)
async def test_sole_traitor_gets_an_ultimatum(ruleset_id, monkeypatch) -> None:
    scripts = {"p01": {"murder": ["p06", "p07"]}, "p06": {"recruit": True}}
    engine = _policy_engine(ruleset_id, traitors=2, scripts=scripts)
    state = engine.game_state

    await _day(engine, monkeypatch, "p00")

    directive = state.recruitment_directives[0]
    assert directive.mode is ULTIMATUM and directive.target_player_id == "p06"
    assert directive.status is RecruitmentStatus.RESOLVED
    assert state.get_player("p06").role is Role.TRAITOR
    history = state.recruitment_history[-1]
    assert history["night_path"] == "ultimatum_accept_collaborative_murder"
    assert state.director_recruitment_policy_history[-1]["mode"] == "sole_traitor_ultimatum"


@pytest.mark.asyncio
async def test_ultimatum_decline_murders_the_target(monkeypatch) -> None:
    scripts = {"p01": {"murder": ["p06"]}, "p06": {"recruit": False}}
    engine = _policy_engine("ie_s2", traitors=2, scripts=scripts)
    await _day(engine, monkeypatch, "p00")
    state = engine.game_state
    assert state.recruitment_history[-1]["night_path"] == "ultimatum_decline_target_murdered"
    assert not state.get_player("p06").alive


# --- modes not listed ---------------------------------------------------------


@pytest.mark.asyncio
async def test_profile_without_standard_offer_never_gets_one(tmp_path, monkeypatch) -> None:
    path = _profile_copy(tmp_path, "ie_s2", "r3_no_standard", ["sole_traitor_ultimatum"])
    engine = _policy_engine(
        "r3_no_standard", traitors=3, ruleset_search_paths=[path]
    )
    state = engine.game_state
    await _day(engine, monkeypatch, "p00")
    assert state.recruitment_directives == []
    assert state.director_recruitment_policy_history[-1]["reason"] == "mode_not_listed"
    assert len(state.murdered_players) == 1  # ordinary murder ran instead
    # No nomination was requested for a mode the profile does not list.
    assert state.director_recruitment_policy_history[-1]["nominations"] == []


@pytest.mark.asyncio
async def test_profile_without_ultimatum_never_gets_one(monkeypatch) -> None:
    # The profile validator ties ``sole_traitor_ultimatum`` to
    # ``early_traitor_depletion.sole_traitor``, whose other values are not
    # executable, so no loadable profile omits it: patch availability instead.
    from src.traitorsim.core.rulesets import ActiveRuleset

    original = ActiveRuleset.recruitment_mode_enabled
    monkeypatch.setattr(
        ActiveRuleset,
        "recruitment_mode_enabled",
        lambda self, mode: getattr(mode, "value", mode) != "sole_traitor_ultimatum"
        and original(self, mode),
    )
    engine = _policy_engine("uk_celebrity_s2", traitors=2)
    state = engine.game_state
    await _day(engine, monkeypatch, "p00")
    assert state.recruitment_directives == []
    assert state.director_recruitment_policy_history[-1]["reason"] == "mode_not_listed"
    assert len(state.murdered_players) == 1


@pytest.mark.asyncio
async def test_uk_s3_never_runs_the_policy(monkeypatch) -> None:
    engine = _policy_engine("uk_s3", traitors=3)
    state = engine.game_state
    await _day(engine, monkeypatch, "p00")
    assert state.recruitment_directives == []
    assert state.director_recruitment_policy_history == []


@pytest.mark.asyncio
async def test_special_modes_are_never_policy_scheduled(monkeypatch) -> None:
    for ruleset_id, traitors in (("uk_celebrity_s2", 3), ("us_s5_new_blood", 3), ("ie_s2", 3)):
        engine = _policy_engine(ruleset_id, traitors=traitors, day=1)
        engine.game_state.day = 1
        await _day(engine, monkeypatch, "p00")
        modes = {d.mode for d in engine.game_state.recruitment_directives}
        assert modes <= {STANDARD, ULTIMATUM}


# --- guards --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_faithful_banishment_never_triggers(monkeypatch) -> None:
    engine = _policy_engine("ie_s2", traitors=3)
    await _day(engine, monkeypatch, "p09")
    assert engine.game_state.recruitment_directives == []
    assert engine.game_state.director_recruitment_policy_history == []


@pytest.mark.asyncio
async def test_no_living_traitor_never_schedules(monkeypatch) -> None:
    engine = _policy_engine("ie_s2", traitors=1)
    state = engine.game_state
    await _day(engine, monkeypatch, "p00")
    assert state.recruitment_directives == []
    assert state.director_recruitment_policy_history[-1]["reason"] == "no_living_traitor"
    # Existing rule (early_traitor_depletion.all_traitors_gone:
    # continue_without_murder): the game goes on, no murder that night.
    assert state.murder_decision_history[-1]["resolution_method"] == "no_living_traitor"
    assert state.finale.status is FinaleStatus.NOT_STARTED


@pytest.mark.asyncio
async def test_explicit_directive_wins_and_is_not_doubled(monkeypatch) -> None:
    scripts = {"p04": {"recruit": True}}
    engine = _policy_engine("ie_s2", traitors=3, scripts=scripts)
    state = engine.game_state
    engine.schedule_recruitment_directive(night=3, mode="standard", target_player_id="p04")
    await _day(engine, monkeypatch, "p00")
    assert [d.target_player_id for d in state.recruitment_directives] == ["p04"]
    assert state.director_recruitment_policy_history[-1]["reason"] == "night_already_scheduled"
    # Traitors were not asked to nominate a second target.
    assert engine.player_agents["p01"].murder_calls == []


@pytest.mark.asyncio
async def test_policy_evaluates_at_most_once_per_night(monkeypatch) -> None:
    engine = _policy_engine("ie_s2", traitors=3)
    state = engine.game_state
    await _day(engine, monkeypatch, "p00")
    await engine._apply_director_recruitment_policy_async()
    assert len(state.recruitment_directives) == 1
    assert len(state.director_recruitment_policy_history) == 1


@pytest.mark.asyncio
async def test_cap_is_initial_traitor_count(monkeypatch) -> None:
    engine = _policy_engine("ie_s2", traitors=3)
    state = engine.game_state
    cap = resolve_ruleset("ie_s2").initial_traitors
    assert cap == 3
    state.director_recruitment_policy_history = [
        {"night": n, "status": "scheduled"} for n in range(-cap, 0)
    ]
    await _day(engine, monkeypatch, "p00")
    assert state.recruitment_directives == []
    assert state.director_recruitment_policy_history[-1]["reason"] == "cap_reached"

    # Recruits from any path count toward the same cap.
    engine = _policy_engine("ie_s2", traitors=3)
    engine.game_state.recruited_players = ["A", "B", "C"]
    await _day(engine, monkeypatch, "p00")
    assert engine.game_state.recruitment_directives == []
    assert engine.game_state.director_recruitment_policy_history[-1]["reason"] == "cap_reached"


@pytest.mark.asyncio
async def test_never_schedules_in_the_finale(monkeypatch) -> None:
    # ie_s2 enters the fire at three: banishing a Traitor at four goes to the
    # fire, so no Turret and no offer.
    engine = _policy_engine("ie_s2", traitors=2, count=4)
    state = engine.game_state
    engine.game_state.phase = GamePhase.ROUNDTABLE
    _stub_roundtable(engine, monkeypatch, "p00")
    await engine._run_roundtable_phase_async()
    assert state.no_murder_final_transition.active is True
    await engine._apply_director_recruitment_policy_async()
    assert state.recruitment_directives == []


@pytest.mark.asyncio
async def test_silent_traitor_banishment_never_triggers(monkeypatch) -> None:
    # uk_celebrity_s2 enters at five and hides the role of the banishment that
    # reaches it: an offer that night would reveal the role, so none runs.
    engine = _policy_engine("uk_celebrity_s2", traitors=3, count=7)
    state = engine.game_state
    engine.game_state.phase = GamePhase.ROUNDTABLE
    _stub_roundtable(engine, monkeypatch, "p00")
    await engine._run_roundtable_phase_async()  # 7 -> 6 alive: still revealed
    assert state.last_traitor_banishment_day == 3
    state.last_traitor_banishment_day = None
    state.day = 4
    engine.game_state.phase = GamePhase.ROUNDTABLE
    _stub_roundtable(engine, monkeypatch, "p01")
    await engine._run_roundtable_phase_async()  # 6 -> 5: silent, fire
    assert "p01" not in state.publicly_revealed_role_ids
    assert state.last_traitor_banishment_day is None


@pytest.mark.asyncio
@pytest.mark.parametrize("ruleset_id", DIRECTOR_PROFILES)
async def test_disabling_the_switch_restores_explicit_only(ruleset_id, monkeypatch) -> None:
    engine = _policy_engine(ruleset_id, traitors=3, director_recruitment_policy=False)
    state = engine.game_state
    await _day(engine, monkeypatch, "p00")
    assert state.recruitment_directives == []
    assert state.director_recruitment_policy_history == []
    assert len(state.murdered_players) == 1


@pytest.mark.asyncio
async def test_enable_recruitment_false_also_disables_the_policy(monkeypatch) -> None:
    engine = _policy_engine("ie_s2", traitors=3, enable_recruitment=False)
    await _day(engine, monkeypatch, "p00")
    assert engine.game_state.recruitment_directives == []
    assert engine.game_state.director_recruitment_policy_history == []


# --- no hidden-role leaks ------------------------------------------------------


@pytest.mark.asyncio
async def test_policy_decisions_never_reach_public_or_faithful_views(monkeypatch) -> None:
    scripts = {pid: {"murder": ["p05"]} for pid in ("p01", "p02")}
    scripts["p05"] = {"recruit": True}
    engine = _policy_engine("ie_s2", traitors=3, scripts=scripts)
    state = engine.game_state
    events_before = len(state.events)

    await _day(engine, monkeypatch, "p00")

    new_events = state.events[events_before:]
    recruitment_events = [e for e in new_events if e["type"] == "RECRUITMENT"]
    # Exactly the existing public-safe resolution event; nothing else added.
    assert [e["data"] for e in recruitment_events] == [{"visibility": "public_safe"}]
    # No new event names the recruit, the mode, or any policy/nomination data
    # (the banishment of p00 is the only roster event).
    public_text = json.dumps(new_events)
    for secret in ("policy", "nominat", "P05", "p05", "standard", "directive"):
        assert secret not in public_text

    for viewer in ("p06", "p07", "p08"):  # living Faithfuls
        text = get_game_state({}, {"game_state": state, "player_id": viewer})["content"][0][
            "text"
        ]
        assert "policy" not in text and "nominat" not in text
        payload = json.loads(text)
        assert "living_traitor_teammates" not in payload["private_knowledge"]
        view = project_knowledge(
            capture_knowledge_snapshot(state), mode="contestant", viewer_id=viewer
        )
        roles = {item["id"]: item["role_visible"] for item in view["roster"]}
        assert roles["p05"] is None  # the recruit stays hidden
    public = project_knowledge(capture_knowledge_snapshot(state), mode="public")
    assert {i["id"]: i["role_visible"] for i in public["roster"]}["p05"] is None
    assert "policy" not in json.dumps(public)


# --- full scripted game --------------------------------------------------------


@pytest.mark.asyncio
async def test_full_scripted_ie_s2_game_recruits_after_traitor_banishments(
    tmp_path, monkeypatch
) -> None:
    import src.traitorsim.core.game_engine_async as engine_module

    def forbidden(*a, **k):
        raise AssertionError("no provider/agent backend may be created")

    monkeypatch.setattr(engine_module, "create_player_backend", forbidden)
    # D1 night-one recruit policy off: this script counts R3 offers only.
    config = GameConfig.from_ruleset(
        "ie_s2",
        voice_mode="disabled",
        max_days=25,
        enable_shields=False,
        director_early_recruit_policy=False,
    )
    bus = EventBus(session_id="r3_full", base_dir=tmp_path / "bus")
    engine = GameEngineAsync(config, event_bus=bus)
    state = _state(count=23, traitors=3, day=1)
    engine.game_state = state
    engine.gm = QuietGM()

    def policy(voter, ballot):
        allowed = ballot["allowed_target_ids"]
        # An omniscient house banishes the lowest-ID living Traitor first.
        traitors = sorted(p.id for p in state.alive_traitors if p.id in allowed)
        return traitors[0] if traitors else max(allowed)

    # Every offer is declined, so the Traitor count falls day by day.
    engine.player_agents = {
        p.id: ScriptedAgent(p, vote_policy=policy, recruit=False) for p in state.players
    }
    result = await engine.run_game_async()

    history = state.director_recruitment_policy_history
    scheduled = [r for r in history if r["status"] == "scheduled"]
    # Day 2: p00 out, two left -> standard (declined, no murder).
    # Day 3: p01 out, one left -> ultimatum (declined, target murdered).
    # Day 4: p02 out, none left -> skipped; Faithful-only days continue.
    assert [(r["night"], r["mode"]) for r in scheduled] == [
        (2, "standard"),
        (3, "sole_traitor_ultimatum"),
    ]
    assert [(r["night"], r["reason"]) for r in history if r["status"] == "skipped"] == [
        (4, "no_living_traitor")
    ]
    paths = [h["night_path"] for h in state.recruitment_history]
    assert paths == ["standard_recruitment_no_murder", "ultimatum_decline_target_murdered"]
    assert scheduled[1]["target_player_id"] in state.murdered_players or state.get_player(
        scheduled[1]["target_player_id"]
    ).alive is False
    assert all(d.status is RecruitmentStatus.RESOLVED for d in state.recruitment_directives)
    assert state.recruited_players == []
    assert state.finale.status is FinaleStatus.ENDED
    assert result == "FAITHFUL"
    records = bus.read_canonical()
    public_text = json.dumps([r.get("public_payload") for r in records])
    for secret in ("nominat", "director_recruitment_policy", "private recruitment"):
        assert secret not in public_text

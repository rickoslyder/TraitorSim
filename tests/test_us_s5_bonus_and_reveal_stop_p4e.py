"""P4e: New Blood's Traitor banishment bonus and reveal cut-off.

Source: traitorsim-research/season-rules-2026-11/us-s05-new-blood.yaml
(``prize.traitor_banish_bonus``: $15,000 for every Traitor banished before the
finale; ``banishment.role_revealed_at_banishment``: every banishment reveals
except the last one before the endgame). ``us_s5_new_blood`` itself stays
unrunnable (accomplice trial and pardon are P4f), so engine tests run a
test-only copy with only those two values neutralised.
"""

from __future__ import annotations

import asyncio
import json
from importlib import resources

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import FinaleStatus, Player
from src.traitorsim.core.ruleset_primitives import unsupported_reasons
from src.traitorsim.core.rulesets import (
    RulesetError,
    UnrunnableRulesetError,
    list_rulesets,
    load_profile,
    resolve_ruleset,
    validate_ruleset,
)
from src.traitorsim.events import EventBus
from src.traitorsim.events.replay import capture_knowledge_snapshot, project_knowledge
from src.traitorsim.mcp.game_tools import get_game_state
from tests.test_ie_s2_runnable_p4b import QuietGM, ScriptedAgent, _engine, _state

NB = "us_s5_new_blood"
NB_TEST = "p4e_new_blood_core"
BONUS = 15000.0
CEILING = 250000.0
_SUFFIX = ": registered vocabulary that the engine cannot execute"
NB_REASONS = [
    "unsupported value 'accomplice_trial' for mechanics.recruitment.modes[2]" + _SUFFIX,
    "unsupported value 'pardon' for mechanics.banishment.override" + _SUFFIX,
]
INFERRED_DETAILS = {
    "prize.adjustments:bonus_on_silent_banishment",
    "prize.adjustments:bonus_pot_ceiling",
    "prize.adjustments:bonus_recruited_traitor",
    "banishment.role_reveal_stops_at:stop_point",
}


def _shipped() -> dict:
    resource = resources.files("src.traitorsim.rulesets").joinpath(f"{NB}.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def _core_profile() -> dict:
    """Shipped New Blood with only the two P4f values neutralised."""
    data = _shipped()
    data["identity"]["id"] = NB_TEST
    modes = [m for m in data["mechanics"]["recruitment"]["modes"] if m != "accomplice_trial"]
    data["mechanics"]["recruitment"]["modes"] = modes
    data["mechanics"]["banishment"]["override"] = "none"
    for claim in data["provenance"]:
        if claim["claim"] == "recruitment.modes":
            claim["value"] = modes
        if claim["claim"] == "banishment.override":
            claim["value"] = "none"
    return data


@pytest.fixture
def nb_dir(tmp_path):
    (tmp_path / f"{NB_TEST}.json").write_text(json.dumps(_core_profile()), encoding="utf-8")
    return tmp_path


def _nb_engine(nb_dir, *, count=8, traitors=2, pot=100000.0, scripts=None):
    engine = _engine(
        _state(count=count, traitors=traitors, day=6),
        ruleset_id=NB_TEST,
        scripts=scripts,
        ruleset_search_paths=[nb_dir],
    )
    engine.game_state.prize_pot = pot
    return engine


def _stub_roundtable(engine, monkeypatch, banish_id):
    """Ordinary Round Table with fixed ballots, no deliberation or reflection."""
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


async def _banish(engine, monkeypatch, banish_id):
    engine.game_state.phase = GamePhase.ROUNDTABLE
    _stub_roundtable(engine, monkeypatch, banish_id)
    await engine._run_roundtable_phase_async()


def _kill(engine, *ids):
    for pid in ids:
        engine.game_state.get_player(pid).alive = False


# --- registry, profile and listing --------------------------------------------


def test_bonus_and_reveal_stop_are_supported_and_nothing_else_moved() -> None:
    assert unsupported_reasons("prize.adjustments", ["traitor_banish_bonus"]) == []
    assert unsupported_reasons("banishment.role_reveal_stops_at", "last_banishment_before_endgame") == []
    for other in (
        "traitor_secret_mission",
        "optional_banishment_night",
        "bribe_to_leave",
        "personal_take_offer",
        "shield_purchase",
        "shield_bid",
        "train_forfeit",
    ):
        assert unsupported_reasons("prize.adjustments", [other])
    for stop in ("never", "finale_banishments", "final_day", "fire_only", "banishment_to_four"):
        assert unsupported_reasons("banishment.role_reveal_stops_at", stop)
    # P4f scope stays refused.
    assert unsupported_reasons("recruitment.modes", ["accomplice_trial"])
    assert unsupported_reasons("banishment.override", "pardon")


def test_every_profiles_reasons_after_p4e() -> None:
    expected = {
        "uk_s3": [],
        "ie_s2": [],
        "uk_celebrity_s2": [],
        "uk_s4": [],
        NB: NB_REASONS,
    }
    listed = {e["id"]: e for e in list_rulesets()}
    assert {k: v["reasons"] for k, v in listed.items()} == expected
    assert {k: v["status"] for k, v in listed.items()} == {
        "uk_s3": "runnable",
        "ie_s2": "runnable",
        "uk_celebrity_s2": "runnable",
        "uk_s4": "runnable",
        NB: "unrunnable",
    }
    with pytest.raises(UnrunnableRulesetError) as caught:
        validate_ruleset(_shipped())
    assert list(caught.value.reasons) == NB_REASONS
    with pytest.raises(UnrunnableRulesetError):
        resolve_ruleset(NB)


def test_shipped_profile_declares_the_sourced_amount_and_inferred_details() -> None:
    shipped = _shipped()
    prize = shipped["mechanics"]["prize"]
    assert prize["adjustments"] == ["traitor_banish_bonus"]
    assert prize["traitor_banish_bonus"] == 15000 and prize["ceiling"] == 250000
    assert shipped["mechanics"]["banishment"]["role_reveal_stops_at"] == "last_banishment_before_endgame"
    claims = {c["claim"]: c for c in shipped["provenance"]}
    assert claims["prize.traitor_banish_bonus"]["confidence"] == "fan-wiki"
    assert claims["prize.adjustments:bonus_timing"]["confidence"] == "fan-wiki"
    for detail in INFERRED_DETAILS:
        assert claims[detail]["confidence"] == "inferred"


def test_core_copy_loads_with_the_two_mechanics_as_rules(nb_dir) -> None:
    profile = load_profile(NB_TEST, search_paths=[nb_dir])
    rules = set(profile["fidelity"]["rules"])
    assert {"prize.adjustments", "prize.traitor_banish_bonus", "banishment.role_reveal_stops_at"} <= rules
    gaps = {g["parameter"]: g["reason"] for g in profile["fidelity"]["gaps"]}
    for detail in INFERRED_DETAILS:
        assert gaps[detail] == "confidence inferred"
    assert "unsupported by engine" not in gaps.values()
    active = resolve_ruleset(NB_TEST, search_paths=[nb_dir])
    assert active.traitor_banish_bonus == BONUS
    assert active.prize_ceiling == CEILING
    assert active.round_table_reveal_stops_at_final is True


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda m: m["prize"].pop("traitor_banish_bonus"), "declared exactly when"),
        (lambda m: m["prize"].__setitem__("adjustments", []), "declared exactly when"),
        (lambda m: m["prize"].__setitem__("traitor_banish_bonus", 0), "must be positive"),
        (
            lambda m: m.__setitem__(
                "seer",
                {
                    "enabled": True,
                    "source": "mission_biggest_personal_bank",
                    "timing": "after_banishment_before_final_round_table",
                    "uses": 1,
                    "reveal": "private_true_role_to_seer",
                    "seer_revealed_to_target": False,
                    "post_reveal_murder": "none_final_sequence",
                },
            ),
            "roster-driven finale entry",
        ),
    ],
)
def test_bonus_and_reveal_stop_cross_field_checks_fail_closed(mutate, message) -> None:
    data = _core_profile()
    mutate(data["mechanics"])
    data["provenance"] = [
        c for c in data["provenance"] if c["claim"] not in ("prize.traitor_banish_bonus", "prize.adjustments", "finale.role_reveal")
    ]
    with pytest.raises(RulesetError, match=message):
        validate_ruleset(data)


def test_bonus_amount_is_rejected_by_profiles_without_the_adjustment() -> None:
    from pathlib import Path

    fixture = Path(__file__).resolve().parent / "fixtures" / "rulesets" / "minimal_alt.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    data["mechanics"]["prize"]["traitor_banish_bonus"] = 1000
    with pytest.raises(RulesetError, match="declared exactly when"):
        validate_ruleset(data)


# --- traitor banishment bonus -------------------------------------------------


@pytest.mark.asyncio
async def test_revealed_traitor_banishment_adds_the_bonus(nb_dir, monkeypatch) -> None:
    engine = _nb_engine(nb_dir)  # 8 alive, fire at 5: banishing to 7 is revealed
    state = engine.game_state
    await _banish(engine, monkeypatch, "p00")
    assert "p00" in state.publicly_revealed_role_ids
    assert state.prize_pot == 100000.0 + BONUS
    assert state.prize_adjustment_history == [
        {
            "day": 6,
            "adjustment": "traitor_banish_bonus",
            "player_id": "p00",
            "bonus": BONUS,
            "applied": BONUS,
            "pot_before": 100000.0,
            "pot_after": 115000.0,
        }
    ]
    events = [e for e in state.events if e["type"] == "PRIZE_ADJUSTMENT"]
    assert len(events) == 1 and events[0]["target"] == "p00"
    assert state.to_export_dict()["prize_adjustment_history"] == state.prize_adjustment_history


@pytest.mark.asyncio
async def test_faithful_banishment_adds_nothing(nb_dir, monkeypatch) -> None:
    engine = _nb_engine(nb_dir)
    await _banish(engine, monkeypatch, "p07")
    assert "p07" in engine.game_state.publicly_revealed_role_ids
    assert engine.game_state.prize_pot == 100000.0
    assert engine.game_state.prize_adjustment_history == []


@pytest.mark.asyncio
async def test_each_pre_finale_traitor_banishment_counts_once(nb_dir, monkeypatch) -> None:
    # Tomica then Joe: two Traitors banished before the finale, two bonuses.
    engine = _nb_engine(nb_dir, count=9, traitors=3)
    await _banish(engine, monkeypatch, "p00")
    await _banish(engine, monkeypatch, "p01")
    assert engine.game_state.prize_pot == 100000.0 + 2 * BONUS
    assert [r["player_id"] for r in engine.game_state.prize_adjustment_history] == ["p00", "p01"]


@pytest.mark.asyncio
async def test_recruited_traitor_counts_like_an_original(nb_dir, monkeypatch) -> None:
    engine = _nb_engine(nb_dir)
    recruit = engine.game_state.get_player("p05")
    recruit.role = Role.TRAITOR
    recruit.was_recruited = True
    await _banish(engine, monkeypatch, "p05")
    assert engine.game_state.prize_pot == 100000.0 + BONUS


@pytest.mark.parametrize(
    "pot, applied",
    [(240000.0, 10000.0), (CEILING, 0.0), (CEILING - BONUS, BONUS)],
)
@pytest.mark.asyncio
async def test_bonus_never_lifts_the_pot_above_the_ceiling(nb_dir, monkeypatch, pot, applied) -> None:
    engine = _nb_engine(nb_dir, pot=pot)
    await _banish(engine, monkeypatch, "p00")
    assert engine.game_state.prize_pot == min(pot + BONUS, CEILING)
    record = engine.game_state.prize_adjustment_history[-1]
    assert record["applied"] == applied and record["bonus"] == BONUS


@pytest.mark.asyncio
async def test_bonus_never_reduces_a_pot_already_above_the_ceiling(nb_dir, monkeypatch) -> None:
    engine = _nb_engine(nb_dir, pot=CEILING + 500)
    await _banish(engine, monkeypatch, "p00")
    assert engine.game_state.prize_pot == CEILING + 500
    assert engine.game_state.prize_adjustment_history[-1]["applied"] == 0.0


@pytest.mark.asyncio
async def test_silent_stop_point_traitor_banishment_adds_no_bonus(nb_dir, monkeypatch) -> None:
    engine = _nb_engine(nb_dir)
    _kill(engine, "p07", "p06")  # 6 alive: the next banishment reaches the fire at 5
    await _banish(engine, monkeypatch, "p00")
    state = engine.game_state
    assert "p00" not in state.publicly_revealed_role_ids
    assert state.no_murder_final_transition.active is True
    # A moving pot would reveal the role, so nothing is added (inferred).
    assert state.prize_pot == 100000.0
    assert state.prize_adjustment_history == []


class FireAgent:
    def __init__(self, player, decisions=(), ballots=()):
        self.player = player
        self.decisions = list(decisions)
        self.ballots = list(ballots)
        self.tool_context = {}

    async def decide_finale_end_banish_async(self, finale_round, allowed_options):
        return self.decisions.pop(0) if self.decisions else None

    async def cast_finale_banishment_vote_async(self, finale_round, subround, allowed_target_ids, public_rounds):
        return self.ballots.pop(0) if self.ballots else None


@pytest.mark.asyncio
async def test_fire_banishment_of_a_traitor_never_adds_the_bonus(nb_dir) -> None:
    # Katie was banished in the finale: no third bonus.
    engine = _nb_engine(nb_dir, count=5, traitors=2)
    state = engine.game_state
    END = {"decision": "end", "explanation": "End."}
    BANISH = {"decision": "banish", "explanation": "Again."}
    engine.player_agents = {
        p.id: FireAgent(
            p,
            decisions=[BANISH, END],
            ballots=[{"target_player_id": "p01" if p.id == "p00" else "p00", "explanation": "x"}],
        )
        for p in state.players
    }
    state.phase = GamePhase.ROUNDTABLE
    assert engine._enter_finale_at_entry_count(reason="test_entry") is True
    await engine._run_final_firepit_async()
    assert state.finale.banished_player_ids == ["p00"]
    assert state.finale.status is FinaleStatus.ENDED
    assert state.prize_pot == 100000.0
    assert state.prize_adjustment_history == []
    # Direct calls once the finale has started are inert too.
    engine._apply_traitor_banish_bonus(state.get_player("p01"))
    assert state.prize_pot == 100000.0


@pytest.mark.asyncio
async def test_uk_s3_traitor_banishment_is_unchanged(monkeypatch) -> None:
    engine = _engine(_state(count=8, traitors=3, day=3), ruleset_id="uk_s3")
    engine.game_state.prize_pot = 5000.0
    assert engine.ruleset.traitor_banish_bonus is None
    assert engine.ruleset.round_table_reveal_stops_at_final is False
    await _banish(engine, monkeypatch, "p00")
    state = engine.game_state
    assert "p00" in state.publicly_revealed_role_ids
    assert state.prize_pot == 5000.0
    assert state.prize_adjustment_history == []
    assert not [e for e in state.events if e["type"] == "PRIZE_ADJUSTMENT"]


@pytest.mark.parametrize("ruleset_id", ["ie_s2", "uk_celebrity_s2", "uk_s4"])
def test_other_runnable_profiles_have_no_bonus_and_keep_their_stop(ruleset_id) -> None:
    active = resolve_ruleset(ruleset_id)
    assert active.traitor_banish_bonus is None
    assert active.mechanics["banishment"]["role_reveal_stops_at"] == "final_round_table_and_fire"
    assert active.round_table_reveal_stops_at_final is True


# --- reveal stop ------------------------------------------------------------


@pytest.mark.asyncio
async def test_banishments_above_the_stop_point_reveal_roles(nb_dir, monkeypatch) -> None:
    engine = _nb_engine(nb_dir)  # 8 -> 7 -> 6 are both above the fire at 5
    await _banish(engine, monkeypatch, "p07")
    await _banish(engine, monkeypatch, "p06")
    state = engine.game_state
    assert {"p07", "p06"} <= state.publicly_revealed_role_ids
    assert state.no_murder_final_transition.active is False
    revealed = [e for e in state.events if e["type"] == "PRIZE_ADJUSTMENT"]
    assert revealed == []


@pytest.mark.asyncio
async def test_last_banishment_before_the_endgame_is_silent_in_every_player_view(
    nb_dir, monkeypatch, tmp_path
) -> None:
    engine = GameEngineAsync(
        GameConfig.from_ruleset(NB_TEST, ruleset_search_paths=[nb_dir], voice_mode="disabled"),
        event_bus=EventBus(session_id="p4e_silent", base_dir=tmp_path / "bus"),
    )
    state = _state(count=8, traitors=2, day=9)
    engine.game_state = state
    engine.gm = QuietGM()
    calls = []

    async def announce(name, role, *a, **k):
        calls.append(role)
        return "banished"

    engine.gm.announce_banishment_async = announce
    engine.player_agents = {p.id: ScriptedAgent(p) for p in state.players}
    recruit = state.get_player("p05")
    recruit.role, recruit.was_recruited = Role.TRAITOR, True
    _kill(engine, "p07", "p06")
    await _banish(engine, monkeypatch, "p05")  # 6 -> 5: the last banishment before the fire

    assert calls == ["UNKNOWN"]
    assert "p05" not in state.publicly_revealed_role_ids
    assert state.no_murder_final_transition.active is True
    records = engine.event_bus.read_canonical()
    banished = [r for r in records if r["type"] == "player_banished"]
    assert len(banished) == 1
    assert banished[0]["public_payload"]["role_revealed"] is False
    assert "role" not in banished[0]["public_payload"]
    banishment_events = [e for e in state.events if e["data"].get("role_revealed") is False]
    assert all("role" not in e["data"] for e in banishment_events)

    snapshot = capture_knowledge_snapshot(state)
    public = project_knowledge(snapshot, mode="public")
    assert {i["id"]: i["role_visible"] for i in public["roster"]}["p05"] is None
    for viewer in ("p02", "p03", "p04"):  # living Faithfuls
        view = project_knowledge(snapshot, mode="contestant", viewer_id=viewer)
        assert {i["id"]: i["role_visible"] for i in view["roster"]}["p05"] is None
        assert "living_traitor_team" not in view
        payload = json.loads(get_game_state({}, {"game_state": state, "player_id": viewer})["content"][0]["text"])
        assert "living_traitor_teammates" not in payload["private_knowledge"]
        assert "prize_adjustment" not in json.dumps(payload)
    # Existing policy: the audience overlay sees every role.
    audience = project_knowledge(snapshot, mode="audience", viewer_id="p02")
    assert {i["id"]: i["role_visible"] for i in audience["roster"]}["p05"] == "traitor"
    # The pot did not move, so it cannot reveal the role either.
    assert state.prize_adjustment_history == []


@pytest.mark.asyncio
async def test_murder_reaching_the_entry_count_silences_no_round_table(nb_dir, monkeypatch) -> None:
    engine = _nb_engine(nb_dir)
    _kill(engine, "p07", "p06")  # 6 alive
    await _banish(engine, monkeypatch, "p05")
    assert "p05" not in engine.game_state.publicly_revealed_role_ids
    # Re-run from 7 alive where a murder (not a banishment) reaches five.
    engine = _nb_engine(nb_dir)
    _kill(engine, "p07")  # 7 alive
    await _banish(engine, monkeypatch, "p06")  # 7 -> 6: revealed
    assert "p06" in engine.game_state.publicly_revealed_role_ids
    _kill(engine, "p05")  # night murder: 6 -> 5

    async def forbidden(*a, **k):
        raise AssertionError("ordinary Round Table ran at the entry count")

    monkeypatch.setattr(engine, "_run_public_deliberation_async", forbidden)
    engine.game_state.phase = GamePhase.ROUNDTABLE
    await engine._run_roundtable_phase_async()
    transition = engine.game_state.no_murder_final_transition
    assert transition.active is True
    assert transition.transition_reason == "roster_at_finale_entry_count_before_round_table"


# --- full scripted game -------------------------------------------------------


@pytest.mark.asyncio
async def test_full_scripted_new_blood_core_game(nb_dir, tmp_path, monkeypatch) -> None:
    import src.traitorsim.core.game_engine_async as engine_module

    def forbidden(*a, **k):
        raise AssertionError("no provider/agent backend may be created")

    monkeypatch.setattr(engine_module, "create_player_backend", forbidden)
    # Shields off: random mission shields would otherwise decide whether a
    # murder or a banishment reaches the entry count.
    config = GameConfig.from_ruleset(
        NB_TEST, ruleset_search_paths=[nb_dir], voice_mode="disabled", max_days=25, enable_shields=False
    )
    bus = EventBus(session_id="p4e_full", base_dir=tmp_path / "bus")
    engine = GameEngineAsync(config, event_bus=bus)
    state = _state(count=22, traitors=2, day=1)
    engine.game_state = state
    engine.gm = QuietGM()

    def policy(voter, ballot):
        allowed = ballot["allowed_target_ids"]
        if "p00" in allowed:
            return "p00"  # banish the first Traitor at the first Round Table
        others = [pid for pid in allowed if pid not in ("p01", "p05")]
        return max(others or allowed)

    engine.player_agents = {
        p.id: ScriptedAgent(p, vote_policy=policy, recruit=(p.id == "p05")) for p in state.players
    }
    # Night one: a standard offer replaces the murder, so on this 22-player
    # schedule a Round Table banishment (not a murder) reaches five.
    engine.schedule_recruitment_directive(night=1, mode="standard", target_player_id="p05")
    result = await engine.run_game_async()

    assert state.get_player("p05").role is Role.TRAITOR and state.get_player("p05").was_recruited
    assert result in ("TRAITOR", "FAITHFUL")
    history = state.prize_adjustment_history
    assert [r["player_id"] for r in history] == ["p00"]
    assert history[0]["applied"] == BONUS
    assert state.prize_pot <= CEILING or history[0]["pot_before"] > CEILING
    transition = state.no_murder_final_transition
    assert transition.target_roster == 5 and transition.target_match is True
    assert transition.transition_reason == "roster_reached_finale_entry_count"
    assert len(state.finale.initial_roster_ids) == 5
    assert state.finale.status is FinaleStatus.ENDED
    assert state.prize_award["currency"] == "USD"
    assert state.prize_award["pot"] == state.prize_pot

    records = bus.read_canonical()
    banished = [r["public_payload"] for r in records if r["type"] == "player_banished"]
    assert banished[0]["player_id"] == "p00" and banished[0]["role"] == "traitor"
    assert all(b["role_revealed"] is True for b in banished[:-1])
    assert banished[-1]["role_revealed"] is False and "role" not in banished[-1]
    assert banished[-1]["player_id"] not in state.publicly_revealed_role_ids
    for finalist in state.finale.banished_player_ids:
        assert finalist not in state.publicly_revealed_role_ids
    finalist_events = [r["public_payload"] for r in records if r["type"] == "finalist_banished"]
    assert all(e["role_revealed"] is False for e in finalist_events)
    murdered = [r for r in records if r["type"] == "player_murdered"]
    assert len(murdered) == len(state.murdered_players)
    assert any(r["type"] == "game_ended" for r in records)
    # The recruit never reaches a Faithful or public view before the end.
    for record in records:
        if record["type"] == "game_ended":
            break
        knowledge = record["knowledge"]
        public = project_knowledge(knowledge, mode="public")
        assert {i["id"]: i["role_visible"] for i in public["roster"]}["p05"] is None
        faithful = next(
            i["id"] for i in knowledge["roster"] if i["role"] == "faithful" and i["alive"]
        )
        view = project_knowledge(knowledge, mode="contestant", viewer_id=faithful)
        assert {i["id"]: i["role_visible"] for i in view["roster"]}["p05"] is None
    public_text = json.dumps([r["public_payload"] for r in records])
    assert "private recruitment" not in public_text

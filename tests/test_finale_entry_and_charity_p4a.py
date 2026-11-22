"""P4a: variable finale entry (3/4/5) and the charity prize beneficiary.

Deterministic scripted-engine tests; no provider is ever called. Fixture
profiles are derived from ``tests/fixtures/rulesets/minimal_alt.json``
(Seer disabled, so the fire starts when the living roster reaches
``finale.entry_count``) and written to ``tmp_path``.
"""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from pathlib import Path

import pytest

from src.traitorsim.core.config import CHARITY_FINALE_INSTRUCTION, GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import FinaleStatus, GameState, Player, TrustMatrix
from src.traitorsim.core.ruleset_primitives import unsupported_reasons
from src.traitorsim.core.rulesets import (
    UnrunnableRulesetError,
    list_rulesets,
    load_ruleset,
    resolve_ruleset,
)
from src.traitorsim.events.projection import build_projection_from_state

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "rulesets"
_SUFFIX = ": registered vocabulary that the engine cannot execute"


def _write_profile(tmp_path: Path, entry_count: int, beneficiary: str = "personal") -> str:
    data = json.loads((FIXTURES / "minimal_alt.json").read_text(encoding="utf-8"))
    ruleset_id = f"p4a_entry_{entry_count}_{beneficiary}"
    data["identity"]["id"] = ruleset_id
    data["mechanics"]["finale"]["entry_count"] = entry_count
    data["mechanics"]["prize"]["beneficiary"] = beneficiary
    (tmp_path / f"{ruleset_id}.json").write_text(json.dumps(data), encoding="utf-8")
    return ruleset_id


class ScriptedAgent:
    def __init__(self, player, decisions=(), ballots=()):
        self.player = player
        self.decisions = list(decisions)
        self.ballots = list(ballots)
        self.tool_context = {}

    async def decide_finale_end_banish_async(self, finale_round, allowed_options):
        return self.decisions.pop(0) if self.decisions else None

    async def cast_finale_banishment_vote_async(
        self, finale_round, subround, allowed_target_ids, public_rounds
    ):
        return self.ballots.pop(0) if self.ballots else None


class RecordingGM:
    def __init__(self):
        self.finale_calls = []

    async def announce_game_start_async(self, *args, **kwargs):
        return "start"

    async def announce_finale_async(self, *args, **kwargs):
        self.finale_calls.append((args, kwargs))
        return "finale"

    async def announce_banishment_async(self, *args, **kwargs):
        return "banished"


def _engine(tmp_path, entry_count, *, beneficiary="personal", alive, traitors=1):
    ruleset_id = _write_profile(tmp_path, entry_count, beneficiary)
    engine = GameEngineAsync(
        GameConfig.from_ruleset(
            ruleset_id,
            ruleset_search_paths=[tmp_path],
            enable_event_log=False,
            voice_mode="disabled",
        )
    )
    state = GameState(day=7)
    state.players = [
        Player(
            id=f"p{i}",
            name=f"P{i}",
            role=Role.TRAITOR if i < traitors else Role.FAITHFUL,
            alive=i < alive,
        )
        for i in range(10)
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    state.prize_pot = 30000.0
    engine.game_state = state
    engine.gm = RecordingGM()
    return engine


def _script(engine, scripts):
    engine.player_agents = {
        p.id: ScriptedAgent(p, **scripts.get(p.id, {}))
        for p in engine.game_state.players
        if p.alive
    }


def _stub_roundtable(engine, monkeypatch, banish_id):
    """Ordinary Round Table with fixed ballots, no deliberation or reflection."""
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


END = {"decision": "end", "explanation": "End."}
BANISH = {"decision": "banish", "explanation": "Again."}


# --- registry: only the two fixed values moved ------------------------------


def test_registry_supports_entry_3_4_5_and_charity_only() -> None:
    for count in (3, 4, 5):
        assert unsupported_reasons("finale.entry_count", count) == []
    assert unsupported_reasons("finale.entry_count", 2)
    assert unsupported_reasons("finale.entry_count", "3_or_4")
    assert unsupported_reasons("prize.beneficiary", "charity") == []
    assert unsupported_reasons("prize.beneficiary", "personal") == []


SHRUNK_REASONS = {
    "uk_celebrity_s2": [
        "unsupported value 'duel' for mechanics.recruitment.modes[2]" + _SUFFIX,
    ],
    "ie_s2": [
        "unsupported value 'early_recruit_chooses_murder' for mechanics.recruitment.modes[2]"
        + _SUFFIX,
        "unsupported value 'dagger_chest' for mechanics.banishment.tie_second" + _SUFFIX,
    ],
    "us_s5_new_blood": [
        "unsupported value 'traitor_banish_bonus' for mechanics.prize.adjustments[0]" + _SUFFIX,
        "unsupported value 'accomplice_trial' for mechanics.recruitment.modes[2]" + _SUFFIX,
        "unsupported value 'last_banishment_before_endgame' for "
        "mechanics.banishment.role_reveal_stops_at" + _SUFFIX,
        "unsupported value 'pardon' for mechanics.banishment.override" + _SUFFIX,
    ],
    "uk_s4": [
        "unsupported value 'shortlist' for mechanics.murder.mode" + _SUFFIX,
        "unsupported value 'shortlist_only' for mechanics.murder.pool" + _SUFFIX,
        "unsupported value 'secret_traitor' for mechanics.twists.enabled[0]" + _SUFFIX,
    ],
}


@pytest.mark.parametrize("ruleset_id", sorted(SHRUNK_REASONS))
def test_season_profiles_stay_refused_with_only_the_fixed_reasons_removed(ruleset_id) -> None:
    with pytest.raises(UnrunnableRulesetError) as caught:
        load_ruleset(ruleset_id)
    assert list(caught.value.reasons) == SHRUNK_REASONS[ruleset_id]
    listed = {entry["id"]: entry for entry in list_rulesets()}
    assert listed[ruleset_id]["status"] == "unrunnable"
    assert listed[ruleset_id]["reasons"] == SHRUNK_REASONS[ruleset_id]
    joined = " ".join(caught.value.reasons)
    assert "finale.entry_count" not in joined and "prize.beneficiary" not in joined


def test_uk_s3_mechanics_unchanged() -> None:
    active = resolve_ruleset("uk_s3")
    assert active.finale_contract["target_roster"] == 4
    assert active.prize_beneficiary == "personal"
    assert active.finale_entry_by_roster is False  # Seer-gated entry kept
    assert "ruleset_prize_beneficiary" not in active.projection_fields()


# --- entry at the profile's roster size -------------------------------------


@pytest.mark.parametrize("entry_count", [3, 4, 5])
@pytest.mark.asyncio
async def test_fire_starts_when_roundtable_banishment_reaches_entry_count(
    tmp_path, monkeypatch, entry_count
) -> None:
    engine = _engine(tmp_path, entry_count, alive=entry_count + 1)
    _script(engine, {})
    _stub_roundtable(engine, monkeypatch, banish_id=f"p{entry_count}")
    await engine._run_roundtable_phase_async()
    transition = engine.game_state.no_murder_final_transition
    assert transition.active is True
    assert engine.game_state.phase is GamePhase.FINAL_FIREPIT
    assert len(transition.surviving_roster_ids) == entry_count
    assert transition.target_roster == entry_count
    assert transition.target_match is True
    assert transition.transition_reason == "roster_reached_finale_entry_count"


@pytest.mark.parametrize("entry_count", [3, 4, 5])
@pytest.mark.asyncio
async def test_no_fire_above_entry_count(tmp_path, monkeypatch, entry_count) -> None:
    engine = _engine(tmp_path, entry_count, alive=entry_count + 2)
    _script(engine, {})
    _stub_roundtable(engine, monkeypatch, banish_id=f"p{entry_count + 1}")
    await engine._run_roundtable_phase_async()
    assert engine.game_state.no_murder_final_transition.active is False
    assert len(engine.game_state.alive_players) == entry_count + 1


@pytest.mark.parametrize("entry_count", [3, 4, 5])
@pytest.mark.asyncio
async def test_murder_to_entry_count_replaces_the_next_roundtable(
    tmp_path, monkeypatch, entry_count
) -> None:
    engine = _engine(tmp_path, entry_count, alive=entry_count)
    _script(engine, {})

    async def forbidden(*a, **k):
        raise AssertionError("ordinary Round Table ran at the entry count")

    monkeypatch.setattr(engine, "_run_public_deliberation_async", forbidden)
    await engine._run_roundtable_phase_async()
    transition = engine.game_state.no_murder_final_transition
    assert transition.active is True
    assert transition.transition_reason == "roster_at_finale_entry_count_before_round_table"
    assert len(engine.game_state.alive_players) == entry_count


@pytest.mark.asyncio
async def test_uk_s3_roundtable_does_not_enter_fire_without_the_seer(monkeypatch) -> None:
    engine = GameEngineAsync(
        GameConfig(total_players=5, num_traitors=1, enable_event_log=False, voice_mode="disabled")
    )
    state = GameState(day=8)
    state.players = [
        Player(id=f"p{i}", name=f"P{i}", role=Role.TRAITOR if i == 0 else Role.FAITHFUL)
        for i in range(5)
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    engine.game_state = state
    engine.gm = RecordingGM()
    _script(engine, {})
    _stub_roundtable(engine, monkeypatch, banish_id="p4")
    await engine._run_roundtable_phase_async()
    assert len(state.alive_players) == 4
    assert state.no_murder_final_transition.active is False


# --- the fire loop at 3, 4 and 5 --------------------------------------------


async def _enter_fire(engine) -> None:
    engine.game_state.phase = GamePhase.ROUNDTABLE
    assert engine._enter_finale_at_entry_count(reason="test_entry") is True


@pytest.mark.parametrize("entry_count", [3, 4, 5])
@pytest.mark.asyncio
async def test_unanimous_end_ends_at_entry(tmp_path, entry_count) -> None:
    engine = _engine(tmp_path, entry_count, alive=entry_count)
    _script(engine, {f"p{i}": {"decisions": [END]} for i in range(entry_count)})
    await _enter_fire(engine)
    winner = await engine._run_final_firepit_async()
    finale = engine.game_state.finale
    assert winner is Role.TRAITOR
    assert finale.terminal_condition == "unanimous_end"
    assert finale.initial_roster_ids == [f"p{i}" for i in range(entry_count)]
    assert len(finale.decision_rounds) == 1
    assert finale.banished_player_ids == []


@pytest.mark.parametrize("entry_count", [3, 4, 5])
@pytest.mark.asyncio
async def test_one_banish_again_forces_banishment_then_auto_end_at_two(
    tmp_path, entry_count
) -> None:
    engine = _engine(tmp_path, entry_count, alive=entry_count)
    rounds = entry_count - 2
    # p1 always says Banish Again; everyone else wants to End. Everyone
    # targets the highest-numbered living player, so p0 (Traitor) survives.
    scripts = {}
    for i in range(entry_count):
        decisions = [BANISH if i == 1 else END for _ in range(rounds)]
        ballots = []
        for r in range(rounds):
            target = entry_count - 1 - r
            if target == i:
                target = target - 1
            ballots.append({"target_player_id": f"p{target}", "explanation": "x"})
        scripts[f"p{i}"] = {"decisions": decisions, "ballots": ballots}
    _script(engine, scripts)
    await _enter_fire(engine)
    winner = await engine._run_final_firepit_async()
    finale = engine.game_state.finale
    assert len(finale.decision_rounds) == rounds
    assert len(finale.banished_player_ids) == rounds
    assert len(engine.game_state.alive_players) == 2
    assert finale.terminal_condition == "minimum_roster_reached"
    assert winner is Role.TRAITOR
    # Profile reveal policy: fire banishments never reveal roles.
    assert set(finale.banished_player_ids).isdisjoint(
        engine.game_state.publicly_revealed_role_ids
    )
    assert all(
        e["data"].get("role_revealed") is False
        for e in engine.game_state.events
        if e["type"] == "FINALIST_BANISHED"
    )


@pytest.mark.parametrize(
    "entry_count, traitors, expected_role, expected_recipients",
    [
        (3, 1, "traitor", ["p0"]),
        (4, 2, "traitor", ["p0", "p1"]),
        (5, 0, "faithful", ["p0", "p1", "p2", "p3", "p4"]),
    ],
)
@pytest.mark.asyncio
async def test_payout_splits_equally_among_traitors_else_faithfuls(
    tmp_path, entry_count, traitors, expected_role, expected_recipients
) -> None:
    engine = _engine(tmp_path, entry_count, alive=entry_count, traitors=traitors)
    _script(engine, {f"p{i}": {"decisions": [END]} for i in range(entry_count)})
    await _enter_fire(engine)
    await engine._run_final_firepit_async()
    await engine._run_game_end_async()
    award = engine.game_state.prize_award
    assert award["beneficiary"] == "personal"
    assert award["recipient_role"] == expected_role
    assert award["recipient_ids"] == expected_recipients
    assert award["pot"] == 30000.0
    assert award["share_per_recipient"] == pytest.approx(30000.0 / len(expected_recipients))
    assert engine.game_state.to_export_dict()["prize_award"] == award


# --- charity beneficiary ----------------------------------------------------


@pytest.mark.asyncio
async def test_charity_beneficiary_in_result_and_projection(tmp_path) -> None:
    engine = _engine(tmp_path, 5, beneficiary="charity", alive=5)
    _script(engine, {f"p{i}": {"decisions": [END]} for i in range(5)})
    await _enter_fire(engine)
    await engine._run_final_firepit_async()
    await engine._run_game_end_async()

    award = engine.game_state.prize_award
    assert award["beneficiary"] == "charity"
    assert award["recipient_ids"] == ["p0"]
    assert award["share_per_recipient"] == 30000.0  # accounting unchanged

    projection = build_projection_from_state(
        engine.game_state, "s", ruleset=engine.ruleset.world_projection_fields()
    ).model_dump(mode="json")
    assert projection["ruleset_prize_beneficiary"] == "charity"
    assert projection["prize_pot"] == 30000.0

    (args, kwargs), = engine.gm.finale_calls
    assert kwargs == {"beneficiary": "charity"}


@pytest.mark.asyncio
async def test_personal_beneficiary_keeps_the_legacy_gm_call(tmp_path) -> None:
    engine = _engine(tmp_path, 4, alive=4)
    _script(engine, {f"p{i}": {"decisions": [END]} for i in range(4)})
    await _enter_fire(engine)
    await engine._run_final_firepit_async()
    await engine._run_game_end_async()
    (args, kwargs), = engine.gm.finale_calls
    assert kwargs == {}
    projection = build_projection_from_state(
        engine.game_state, "s", ruleset=engine.ruleset.world_projection_fields()
    ).model_dump(mode="json")
    assert projection["ruleset_prize_beneficiary"] == "personal"


def test_gm_charity_text_never_describes_personal_winnings(monkeypatch) -> None:
    from src.traitorsim.agents.game_master_interactions import GameMasterInteractions

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    gm = GameMasterInteractions(GameState(), api_key=None, world_bible_path="/nonexistent")
    assert gm.client is None  # offline: no provider call possible
    text = asyncio.run(
        gm.announce_finale_async("TRAITOR", ["P0"], beneficiary="charity")
    )
    lowered = text.lower()
    assert "charit" in lowered
    for phrase in ("winnings", "take home", "keep the money", "pocket"):
        assert phrase not in lowered
    personal = asyncio.run(gm.announce_finale_async("TRAITOR", ["P0"]))
    assert personal == "The game is over. The TRAITORS have won! Survivors: P0"
    assert "winnings" in CHARITY_FINALE_INSTRUCTION  # the prompt forbids it
    assert "never describe it" in CHARITY_FINALE_INSTRUCTION


def test_projection_beneficiary_is_additive_and_optional() -> None:
    projection = build_projection_from_state(GameState(), "s").model_dump(mode="json")
    assert projection["ruleset_prize_beneficiary"] is None
    uk = build_projection_from_state(
        GameState(), "s", ruleset=resolve_ruleset("uk_s3").projection_fields()
    ).model_dump(mode="json")
    assert uk["ruleset_prize_beneficiary"] is None
    assert uk["ruleset_id"] == "uk_s3"


def test_prize_award_is_pure_and_deterministic() -> None:
    active = resolve_ruleset("uk_s3")
    award = active.prize_award(100.0, [("b", "faithful"), ("a", "faithful")])
    assert dict(award) == {
        "beneficiary": "personal",
        "currency": "GBP",
        "pot": 100.0,
        "recipient_ids": ("a", "b"),
        "recipient_role": "faithful",
        "share_per_recipient": 50.0,
    }
    assert deepcopy(dict(award)) == dict(active.prize_award(100.0, [("a", "faithful"), ("b", "faithful")]))

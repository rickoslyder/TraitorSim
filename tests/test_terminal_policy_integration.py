"""Integration: GameEngineAsync UK S3 finale consumes admitted terminal policy."""

from __future__ import annotations

from copy import deepcopy
from unittest.mock import patch

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import FinaleStatus, GameState, Player, TrustMatrix
from src.traitorsim.core.rulesets import RulesetError, load_ruleset, validate_ruleset
from src.traitorsim.core.terminal_policies import (
    UK_S3_VOTE_OR_END,
    US_S2_VOTE_OR_END,
    TerminalPolicyError,
    TerminalTieResolutionKind,
    VoteOrEndChoice,
    VoteOrEndDecision,
    get_admitted_terminal_policy_pack,
    resolve_terminal_tie_deadlock,
    resolve_vote_or_end,
)


ROLES = [Role.TRAITOR, Role.FAITHFUL, Role.FAITHFUL, Role.FAITHFUL]


class FinaleAgent:
    def __init__(self, player, decisions=None, ballots=None):
        self.player = player
        self.decisions = list(decisions or [])
        self.ballots = list(ballots or [])
        self.tool_context = {}

    async def decide_finale_end_banish_async(self, finale_round, allowed_options):
        return self.decisions.pop(0) if self.decisions else None

    async def cast_finale_banishment_vote_async(
        self, finale_round, subround, allowed_target_ids, public_rounds
    ):
        return self.ballots.pop(0) if self.ballots else None


class QuietGM:
    async def announce_finale_async(self, *args, **kwargs):
        return "finale"


def make_state(count=4, roles=ROLES):
    state = GameState(day=9)
    state.players = [
        Player(id=f"p{i}", name=f"P{i}", role=roles[i], alive=i < count)
        for i in range(4)
    ]
    state.trust_matrix = TrustMatrix([player.id for player in state.players])
    state.phase = GamePhase.ROUNDTABLE
    state.activate_no_murder_final_transition(reason="seer_post_banishment_complete")
    return state


def make_engine(state, scripts=None):
    engine = GameEngineAsync(
        GameConfig(
            total_players=4,
            num_traitors=1,
            enable_event_log=False,
            voice_mode="disabled",
        )
    )
    engine.game_state = state
    engine.gm = QuietGM()
    scripts = scripts or {}
    engine.player_agents = {
        player.id: FinaleAgent(player, **scripts.get(player.id, {}))
        for player in state.players
        if player.alive
    }
    return engine


def _raw_contract() -> dict:
    import json
    from importlib import resources

    resource = resources.files("src.traitorsim.rulesets").joinpath("uk_s3.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def test_uk_s3_ruleset_requires_admitted_uk_terminal_policy_pack() -> None:
    contract = load_ruleset("uk_s3")
    assert contract["finale"]["terminal_policy_pack_id"] == "uk_s3_vote_or_end"
    pack = get_admitted_terminal_policy_pack(
        contract["finale"]["terminal_policy_pack_id"]
    )
    assert pack is UK_S3_VOTE_OR_END


@pytest.mark.parametrize(
    "mutate, match",
    [
        (lambda c: c["finale"].pop("terminal_policy_pack_id", None), "terminal policy"),
        (lambda c: c["finale"].__setitem__("terminal_policy_pack_id", ""), "terminal policy"),
        (lambda c: c["finale"].__setitem__("terminal_policy_pack_id", 1), "terminal policy"),
        (
            lambda c: c["finale"].__setitem__("terminal_policy_pack_id", "not_a_pack"),
            "terminal policy|unknown",
        ),
        (
            lambda c: c["finale"].__setitem__(
                "terminal_policy_pack_id", "us_s2_vote_or_end"
            ),
            "terminal policy|edition|uk_s3",
        ),
        (
            lambda c: c["finale"].__setitem__(
                "terminal_policy_pack_id", "au_s2_three_player_dilemma"
            ),
            "terminal policy|edition|uk_s3|vote.or.end|family",
        ),
    ],
)
def test_ruleset_validator_rejects_absent_malformed_unknown_or_mismatched_terminal_policy(
    mutate, match
) -> None:
    corrupted = _raw_contract()
    mutate(corrupted)
    with pytest.raises(RulesetError, match=match):
        validate_ruleset(corrupted)


@pytest.mark.asyncio
async def test_engine_finale_invokes_resolve_vote_or_end_for_unanimous_end():
    state = make_state()
    engine = make_engine(
        state,
        {
            f"p{i}": {
                "decisions": [{"decision": "end", "explanation": f"P{i} ends."}]
            }
            for i in range(4)
        },
    )
    calls: list = []

    def wrapped(*, actor_ids, choices, reveal_order=None):
        calls.append(
            {
                "actor_ids": tuple(actor_ids),
                "choices": dict(choices),
                "reveal_order": reveal_order,
            }
        )
        return resolve_vote_or_end(
            actor_ids=actor_ids, choices=choices, reveal_order=reveal_order
        )

    with patch(
        "src.traitorsim.core.game_engine_async.resolve_vote_or_end",
        side_effect=wrapped,
    ):
        winner = await engine._run_final_firepit_async()

    assert winner is Role.TRAITOR
    assert state.finale.terminal_condition == "unanimous_end"
    assert len(calls) == 1
    assert calls[0]["actor_ids"] == ("p0", "p1", "p2", "p3")
    assert calls[0]["choices"] == {
        "p0": VoteOrEndChoice.END_GAME,
        "p1": VoteOrEndChoice.END_GAME,
        "p2": VoteOrEndChoice.END_GAME,
        "p3": VoteOrEndChoice.END_GAME,
    }
    # Published decision records keep existing end/banish vocabulary.
    record = state.finale.decision_rounds[0]
    assert [entry["decision"] for entry in record["decisions"]] == ["end"] * 4
    assert "decision_round" in state.events[-2]["data"] or any(
        e["type"] == "FINALE_DECISION_ROUND_PUBLISHED" for e in state.events
    )


@pytest.mark.asyncio
async def test_engine_finale_invokes_tie_policy_before_runoff_and_draw():
    state = make_state()
    scripts = {
        "p0": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [{"target_player_id": "p1", "explanation": "One."}],
        },
        "p1": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [{"target_player_id": "p0", "explanation": "Zero."}],
        },
        "p2": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [
                {"target_player_id": "p1", "explanation": "One."},
                {"target_player_id": "p0", "explanation": "Zero."},
            ],
        },
        "p3": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [
                {"target_player_id": "p0", "explanation": "Zero."},
                {"target_player_id": "p1", "explanation": "One."},
            ],
        },
    }
    engine = make_engine(state, scripts)
    vote_calls: list = []
    tie_calls: list = []

    def wrap_vote(**kwargs):
        vote_calls.append(kwargs)
        return resolve_vote_or_end(**kwargs)

    def wrap_tie(*, policy, deadlock_index):
        tie_calls.append({"policy_id": policy.policy_id, "deadlock_index": deadlock_index})
        return resolve_terminal_tie_deadlock(
            policy=policy, deadlock_index=deadlock_index
        )

    with (
        patch(
            "src.traitorsim.core.game_engine_async.resolve_vote_or_end",
            side_effect=wrap_vote,
        ),
        patch(
            "src.traitorsim.core.game_engine_async.resolve_terminal_tie_deadlock",
            side_effect=wrap_tie,
        ),
    ):
        await engine._run_final_firepit_async()

    assert vote_calls, "vote-or-end policy must be consulted"
    assert any(
        c["choices"]
        and any(
            v is VoteOrEndChoice.BANISH_AGAIN
            or v == VoteOrEndChoice.BANISH_AGAIN
            or v == "banish_again"
            for v in c["choices"].values()
        )
        for c in vote_calls
    )
    assert [c["deadlock_index"] for c in tie_calls][:2] == [1, 2]
    assert all(c["policy_id"] == UK_S3_VOTE_OR_END.tie.policy_id for c in tie_calls)
    initial, runoff = state.finale.banishment_rounds[:2]
    assert initial["subround"] == "initial"
    assert runoff["subround"] == "runoff"
    assert runoff["draw"]["algorithm"] == "sha256"
    assert len(runoff["draw"]["digest"]) == 64


@pytest.mark.asyncio
async def test_engine_rejects_mismatched_terminal_pack_before_mutation():
    state = make_state()
    engine = make_engine(
        state,
        {
            f"p{i}": {
                "decisions": [{"decision": "end", "explanation": f"P{i} ends."}]
            }
            for i in range(4)
        },
    )
    before = deepcopy(state.to_export_dict())
    event_count = len(state.events)

    with patch(
        "src.traitorsim.core.game_engine_async.get_admitted_terminal_policy_pack",
        return_value=US_S2_VOTE_OR_END,
    ):
        with pytest.raises(ValueError, match="terminal policy|edition|UK|vote.or.end"):
            await engine._run_final_firepit_async()

    assert state.finale.status is FinaleStatus.NOT_STARTED
    assert state.finale.decision_rounds == []
    assert state.finale.banishment_rounds == []
    assert len(state.events) == event_count
    assert all(p.alive for p in state.players[:4])
    # Authoritative export remains unchanged aside from object identity.
    assert state.to_export_dict()["finale"] == before["finale"]
    assert [e["type"] for e in state.events] == [
        e["type"] for e in before.get("events", state.events)
    ] or len(state.events) == event_count


@pytest.mark.asyncio
async def test_engine_rejects_unknown_terminal_pack_before_mutation():
    state = make_state()
    engine = make_engine(state)

    def boom(pack_id: str):
        raise TerminalPolicyError(f"Unknown terminal policy pack: {pack_id!r}")

    before_status = state.finale.status
    event_count = len(state.events)
    with patch(
        "src.traitorsim.core.game_engine_async.get_admitted_terminal_policy_pack",
        side_effect=boom,
    ):
        with pytest.raises((ValueError, TerminalPolicyError), match="Unknown|terminal"):
            await engine._run_final_firepit_async()

    assert state.finale.status is before_status
    assert state.finale.status is FinaleStatus.NOT_STARTED
    assert len(state.events) == event_count


def test_pure_uk_tie_policy_still_authorizes_runoff_then_draw() -> None:
    first = resolve_terminal_tie_deadlock(policy=UK_S3_VOTE_OR_END.tie, deadlock_index=1)
    second = resolve_terminal_tie_deadlock(policy=UK_S3_VOTE_OR_END.tie, deadlock_index=2)
    assert first.resolution is TerminalTieResolutionKind.RUNOFF_TIED_TARGETS
    assert second.resolution is TerminalTieResolutionKind.DETERMINISTIC_DRAW
    assert first.allow_random_loss is False
    assert second.allow_random_loss is False
    all_end = resolve_vote_or_end(
        actor_ids=("a", "b"),
        choices={"a": VoteOrEndChoice.END_GAME, "b": VoteOrEndChoice.END_GAME},
    )
    assert all_end.decision is VoteOrEndDecision.END

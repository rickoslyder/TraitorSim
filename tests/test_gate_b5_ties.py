"""Gate B5: authoritative UK S3 ordinary ballots, runoffs, and deadlocks."""

import json
from collections import Counter

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix
from src.traitorsim.mcp.game_tools import cast_vote, get_game_state

FALLBACK_MARKER = "fallback"


class BallotAgent:
    def __init__(self, player, votes=(), *, raises=False):
        self.player = player
        self.votes = list(votes)
        self.raises = raises
        self.calls = []
        self.tool_context = {}

    async def cast_vote_async(self):
        context = dict(self.tool_context["active_ballot_round"])
        self.calls.append(context)
        if self.raises:
            raise RuntimeError("provider-private failure")
        if not self.votes:
            return None
        item = self.votes.pop(0)
        if isinstance(item, tuple):
            target, reason = item
            self.tool_context["vote_result"] = {
                "target": target,
                "reasoning": reason,
                "round_id": context["round_id"],
            }
            return target
        return item


@pytest.fixture
def state():
    result = GameState(day=4, phase=GamePhase.ROUNDTABLE)
    result.players = [
        Player(id="p04", name="Dee", role=Role.FAITHFUL),
        Player(id="p02", name="Bea", role=Role.FAITHFUL),
        Player(id="dead", name="Gone", role=Role.TRAITOR, alive=False),
        Player(id="p01", name="Ada", role=Role.TRAITOR),
        Player(id="p03", name="Cy", role=Role.FAITHFUL),
    ]
    result.trust_matrix = TrustMatrix([player.id for player in result.players])
    return result


def engine_for(state, agents=()):
    engine = GameEngineAsync(
        GameConfig(
            total_players=len(state.players),
            num_traitors=1,
            enable_event_log=False,
            voice_mode="disabled",
        )
    )
    engine.game_state = state
    engine.player_agents = {agent.player.id: agent for agent in agents}
    return engine


def active_context(state, player_id="p01", targets=("p02", "p03"), round_id="ordinary"):
    return {
        "player_id": player_id,
        "player": state.get_player(player_id),
        "game_state": state,
        "active_ballot_round": {
            "round_id": round_id,
            "eligible": True,
            "allowed_target_ids": list(targets),
        },
    }


def assert_error(result):
    assert result.get("isError") is True


@pytest.mark.asyncio
async def test_no_tie_records_one_unit_weight_round_for_every_alive_player(state):
    agents = [
        BallotAgent(state.get_player("p01"), [("p02", "reason 1")]),
        BallotAgent(state.get_player("p02"), [("p01", "reason 2")]),
        BallotAgent(state.get_player("p03"), [("p02", "reason 3")]),
        BallotAgent(state.get_player("p04"), [("p02", "reason 4")]),
    ]
    engine = engine_for(state, agents)
    votes = await engine._collect_votes_parallel_async(round_type="ordinary")
    winner, final_votes, info = await engine._resolve_vote_tie_async(
        Counter(votes.values()), votes
    )

    assert winner == "p02"
    assert final_votes == votes
    assert info["initial_tied_ids"] == ["p02"]
    assert len(state.ballot_round_history) == 1
    record = state.ballot_round_history[0]
    assert record["round_type"] == "ordinary"
    assert record["eligible_voter_ids"] == ["p01", "p02", "p03", "p04"]
    assert record["eligible_target_ids"] == ["p01", "p02", "p03", "p04"]
    assert record["tally"] == {"p01": 1, "p02": 3}
    assert record["ballots"] == [
        {"voter_id": voter, "target_id": votes[voter]} for voter in sorted(votes)
    ]
    assert [entry["sequence_index"] for entry in record["public_explanations"]] == [
        1,
        2,
        3,
        4,
    ]
    assert all(
        entry["target_id"] == votes[entry["voter_id"]]
        for entry in record["public_explanations"]
    )


@pytest.mark.asyncio
async def test_highest_tie_constrains_runoff_voters_targets_and_ignores_dagger(state):
    state.get_player("p04").has_dagger = True
    agents = {
        "p01": BallotAgent(state.get_player("p01"), [("p02", "o1")]),
        "p02": BallotAgent(state.get_player("p02"), [("p01", "o2")]),
        "p03": BallotAgent(
            state.get_player("p03"), [("p01", "o3"), ("p02", "runoff 3")]
        ),
        "p04": BallotAgent(
            state.get_player("p04"), [("p02", "o4"), ("p01", "runoff 4")]
        ),
    }
    engine = engine_for(state, agents.values())
    votes = await engine._collect_votes_parallel_async(round_type="ordinary")
    winner, runoff, info = await engine._resolve_vote_tie_async(
        Counter(votes.values()), votes
    )

    assert info["initial_tied_ids"] == ["p01", "p02"]
    assert winner in {"p01", "p02"}
    assert set(runoff) == {"p03", "p04"}
    runoff_record = state.ballot_round_history[1]
    assert runoff_record["eligible_voter_ids"] == ["p03", "p04"]
    assert runoff_record["eligible_target_ids"] == ["p01", "p02"]
    assert agents["p01"].calls == [agents["p01"].calls[0]]
    assert agents["p02"].calls == [agents["p02"].calls[0]]
    assert all(
        call["round_id"] == "runoff"
        for pid in ("p03", "p04")
        for call in agents[pid].calls[1:]
    )
    assert state.ballot_round_history[0]["tally"] == {"p01": 2, "p02": 2}


@pytest.mark.asyncio
async def test_initial_highest_tie_excludes_a_lower_tally_contestant(state):
    extra = Player(id="p05", name="Eve", role=Role.FAITHFUL)
    state.players.append(extra)
    agents = [
        BallotAgent(state.get_player("p01"), [("p02", "o1")]),
        BallotAgent(state.get_player("p02"), [("p01", "o2")]),
        BallotAgent(state.get_player("p03"), [("p01", "o3"), ("p01", "r3")]),
        BallotAgent(state.get_player("p04"), [("p02", "o4"), ("p02", "r4")]),
        BallotAgent(state.get_player("p05"), [("p03", "o5"), ("p01", "r5")]),
    ]
    engine = engine_for(state, agents)
    votes = await engine._collect_votes_parallel_async(round_type="ordinary")
    _, _, info = await engine._resolve_vote_tie_async(Counter(votes.values()), votes)

    assert state.ballot_round_history[0]["tally"] == {
        "p01": 2,
        "p02": 2,
        "p03": 1,
    }
    assert info["initial_tied_ids"] == ["p01", "p02"]
    assert state.ballot_round_history[1]["eligible_target_ids"] == ["p01", "p02"]


@pytest.mark.asyncio
async def test_authoritative_roster_missing_error_and_invalid_agents_receive_ballots(
    state,
):
    agents = [
        BallotAgent(state.get_player("p01"), raises=True),
        BallotAgent(state.get_player("p02"), [("outside", "provider-private text")]),
        BallotAgent(state.get_player("p03"), [("p03", "self private text")]),
        # p04 deliberately has no agent
    ]
    engine = engine_for(state, agents)
    votes = await engine._collect_votes_parallel_async(round_type="ordinary")

    assert set(votes) == {"p01", "p02", "p03", "p04"}
    assert all(target != voter for voter, target in votes.items())
    assert all(target in {"p01", "p02", "p03", "p04"} for target in votes.values())
    assert all(
        FALLBACK_MARKER in reason.lower()
        for reason in engine._latest_vote_explanations.values()
    )
    assert "provider-private" not in json.dumps(engine._latest_vote_explanations)
    assert all("active_ballot_round" not in agent.tool_context for agent in agents)
    assert all("vote_result" not in agent.tool_context for agent in agents)


@pytest.mark.asyncio
async def test_unique_runoff_leader_and_both_public_rounds_survive(state):
    agents = [
        BallotAgent(state.get_player("p01"), [("p02", "ordinary one")]),
        BallotAgent(state.get_player("p02"), [("p01", "ordinary two")]),
        BallotAgent(
            state.get_player("p03"),
            [("p01", "ordinary three"), ("p02", "runoff three")],
        ),
        BallotAgent(
            state.get_player("p04"), [("p02", "ordinary four"), ("p02", "runoff four")]
        ),
    ]
    engine = engine_for(state, agents)
    votes = await engine._collect_votes_parallel_async(round_type="ordinary")
    winner, _, info = await engine._resolve_vote_tie_async(
        Counter(votes.values()), votes
    )

    assert winner == "p02"
    assert info["runoff_still_tied_ids"] == ["p02"]
    assert [record["round_type"] for record in state.ballot_round_history] == [
        "ordinary",
        "runoff",
    ]
    explanations = [
        (record["round_type"], item["voter_id"], item["target_id"], item["explanation"])
        for record in state.ballot_round_history
        for item in record["public_explanations"]
    ]
    assert explanations == [
        ("ordinary", "p01", "p02", "ordinary one"),
        ("ordinary", "p02", "p01", "ordinary two"),
        ("ordinary", "p03", "p01", "ordinary three"),
        ("ordinary", "p04", "p02", "ordinary four"),
        ("runoff", "p03", "p02", "runoff three"),
        ("runoff", "p04", "p02", "runoff four"),
    ]


@pytest.mark.asyncio
async def test_second_deadlock_draws_only_among_runoff_leaders_and_is_replayable():
    async def resolve_once(runoff_targets):
        local = GameState(day=4, phase=GamePhase.ROUNDTABLE)
        local.players = [
            Player(id=pid, name=pid.upper(), role=Role.FAITHFUL)
            for pid in ("a", "b", "c", "v1", "v2", "v3", "v4")
        ]
        agents = [
            BallotAgent(local.get_player(voter), [(target, f"public {voter}")])
            for voter, target in zip(("v1", "v2", "v3", "v4"), runoff_targets)
        ]
        engine = engine_for(local, agents)
        initial = {
            "a": "b",
            "b": "c",
            "c": "a",
            "v1": "a",
            "v2": "b",
            "v3": "c",
            "v4": "a",
        }
        engine._latest_vote_explanations = {voter: "ordinary" for voter in initial}
        winner, _, info = await engine._resolve_vote_tie_async(
            Counter({"a": 2, "b": 2, "c": 2}), initial
        )
        return local, winner, info

    first_state, first_winner, first = await resolve_once(("a", "a", "b", "b"))
    second_state, second_winner, second = await resolve_once(("a", "a", "b", "b"))
    changed_state, _, changed = await resolve_once(("a", "b", "a", "b"))
    assert first["initial_tied_ids"] == ["a", "b", "c"]
    assert first["runoff_still_tied_ids"] == ["a", "b"]
    assert first_winner in {"a", "b"}
    assert first["random_resolution"] is True
    assert first_winner == second_winner
    assert first["draw"] == second["draw"]
    assert changed["draw"]["digest"] != first["draw"]["digest"]
    assert (
        json.loads(json.dumps(first_state.ballot_round_history))
        == first_state.ballot_round_history
    )
    assert (
        json.loads(json.dumps(second_state.ballot_round_history))
        == second_state.ballot_round_history
    )
    assert (
        json.loads(json.dumps(changed_state.ballot_round_history))
        == changed_state.ballot_round_history
    )


@pytest.mark.asyncio
async def test_zero_runoff_voters_records_stable_sha256_draw_across_instances():
    async def resolve(ballots):
        local = GameState(day=7, phase=GamePhase.ROUNDTABLE)
        local.players = [
            Player(id="a", name="A", role=Role.FAITHFUL),
            Player(id="b", name="B", role=Role.TRAITOR),
        ]
        engine = engine_for(local)
        engine._latest_vote_explanations = {"a": "A reason", "b": "B reason"}
        winner, runoff, info = await engine._resolve_vote_tie_async(
            Counter(ballots.values()), ballots
        )
        return winner, runoff, info, local.ballot_round_history

    first = await resolve({"a": "b", "b": "a"})
    second = await resolve({"a": "b", "b": "a"})
    changed = await resolve({"a": "b", "b": "b"})
    assert first[:3] == second[:3]
    winner, runoff, info, history = first
    assert runoff == {}
    assert winner in {"a", "b"}
    assert info["runoff_still_tied_ids"] == ["a", "b"]
    evidence = info["draw"]
    assert evidence["algorithm"] == "sha256-modulo-index-v1"
    assert len(evidence["digest"]) == 64
    assert evidence["candidate_order"] == ["a", "b"]
    assert (
        evidence["selected_id"]
        == evidence["candidate_order"][evidence["selected_index"]]
    )
    assert history[1]["eligible_voter_ids"] == []
    assert history[1]["ballots"] == []
    assert json.loads(json.dumps(history)) == history
    assert changed[2].get("draw", {}).get("digest") != evidence["digest"]


def test_cast_vote_fails_closed_for_authority_phase_round_targets_and_duplicates(state):
    valid_args = {"target_player_id": "p02", "reasoning": "Public reason"}
    context = active_context(state)
    assert cast_vote(valid_args, context).get("isError") is not True
    assert context["vote_result"]["round_id"] == "ordinary"
    assert_error(cast_vote(valid_args, context))

    bad_contexts = []
    missing = active_context(state)
    missing.pop("active_ballot_round")
    bad_contexts.append(missing)
    malformed = active_context(state, round_id="finale")
    bad_contexts.append(malformed)
    ineligible = active_context(state)
    ineligible["active_ballot_round"]["eligible"] = False
    bad_contexts.append(ineligible)
    wrong_phase = active_context(state)
    wrong_phase["game_state"].phase = GamePhase.SOCIAL
    assert_error(cast_vote(valid_args, wrong_phase))
    state.phase = GamePhase.ROUNDTABLE
    mismatch = active_context(state)
    mismatch["player"] = state.get_player("p02")
    bad_contexts.append(mismatch)
    unknown = active_context(state)
    unknown["player_id"] = "unknown"
    bad_contexts.append(unknown)
    dead = active_context(state, player_id="dead")
    bad_contexts.append(dead)

    for bad in bad_contexts:
        assert_error(cast_vote(valid_args, bad))

    for target in ("p01", "p04", "dead", "unknown"):
        assert_error(
            cast_vote({**valid_args, "target_player_id": target}, active_context(state))
        )
    assert_error(cast_vote({**valid_args, "reasoning": " "}, active_context(state)))
    assert_error(
        cast_vote({**valid_args, "reasoning": "x" * 501}, active_context(state))
    )


def test_tied_runoff_contestant_cannot_forge_mcp_vote(state):
    context = active_context(
        state, player_id="p01", targets=("p01", "p02"), round_id="runoff"
    )
    context["active_ballot_round"]["eligible"] = False
    assert_error(cast_vote({"target_player_id": "p02", "reasoning": "forged"}, context))


@pytest.mark.asyncio
async def test_ordinary_publication_is_complete_before_first_runoff_agent_call(state):
    """RED: the shared ordinary reveal must precede every runoff request."""
    order = []

    class SequencingAgent(BallotAgent):
        async def cast_vote_async(self):
            active = self.tool_context["active_ballot_round"]
            if active["round_id"] == "runoff":
                order.append(f"runoff:{self.player.id}")
                assert [r["round_type"] for r in state.ballot_round_history] == [
                    "ordinary"
                ]
                assert self.tool_context["public_ballot_rounds"] == [
                    state.ballot_round_history[0]
                ]
            return await super().cast_vote_async()

    agents = {
        "p01": SequencingAgent(state.get_player("p01"), [("p02", "ordinary 1")]),
        "p02": SequencingAgent(state.get_player("p02"), [("p01", "ordinary 2")]),
        "p03": SequencingAgent(
            state.get_player("p03"), [("p01", "ordinary 3"), ("p02", "runoff 3")]
        ),
        "p04": SequencingAgent(
            state.get_player("p04"), [("p02", "ordinary 4"), ("p02", "runoff 4")]
        ),
    }
    engine = engine_for(state, agents.values())
    engine._emit_event = lambda event_type, payload=None: order.append(event_type.value)

    initial = await engine._collect_votes_parallel_async(round_type="ordinary")
    await engine._resolve_vote_tie_async(Counter(initial.values()), initial)

    assert order[:2] == ["ballot_round_published", "runoff:p03"]
    assert [call["round_id"] for call in agents["p01"].calls] == ["ordinary"]
    assert [call["round_id"] for call in agents["p02"].calls] == ["ordinary"]


def test_public_game_state_exposes_role_free_published_ballot_round(state):
    """RED: unknown viewers receive public ballot evidence, never role knowledge."""
    state.ballot_round_history.append(
        {
            "day": 4,
            "stable_round_id": "roundtable-day-4-ordinary",
            "round_id": "ordinary",
            "round_type": "ordinary",
            "eligible_voter_ids": ["p01"],
            "eligible_target_ids": ["p02"],
            "ballots": [{"voter_id": "p01", "target_id": "p02"}],
            "tally": {"p02": 1},
            "public_explanations": [
                {
                    "voter_id": "p01",
                    "target_id": "p02",
                    "explanation": "Public observation only.",
                }
            ],
            "initial_tied_ids": ["p02"],
            "runoff_still_tied_ids": [],
            "resolution": {},
        }
    )

    result = get_game_state({}, {"game_state": state, "player_id": "unknown"})
    public = json.loads(result["content"][0]["text"])
    assert public["published_ballot_rounds"] == state.ballot_round_history
    encoded = json.dumps(public["published_ballot_rounds"]).lower()
    assert "public observation only" in encoded
    assert all(
        term not in encoded for term in ("role", "provider", "private", "prompt")
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("tie", [False, True])
async def test_each_publication_precedes_banishment_liveness_mutation_and_cleans_context(
    state, tie
):
    """Ordinary and optional runoff reveals happen once while everyone is alive."""
    votes = {
        "p01": [("p02", "ordinary 1")],
        "p02": [("p01", "ordinary 2")],
        "p03": [("p02" if not tie else "p01", "ordinary 3")],
        "p04": [("p02", "ordinary 4")],
    }
    if tie:
        votes["p03"].append(("p02", "runoff 3"))
        votes["p04"].append(("p02", "runoff 4"))
    agents = [
        BallotAgent(
            state.get_player(player_id),
            player_votes,
            raises=not tie and player_id == "p01",
        )
        for player_id, player_votes in votes.items()
    ]
    engine = engine_for(state, agents)

    async def no_deliberation():
        return []

    async def no_reflection(_events):
        return None

    class GM:
        async def announce_banishment_async(self, *_args, **_kwargs):
            return "Public banishment announcement"

    publications = []

    def capture_event(event_type, payload=None):
        if event_type.value == "ballot_round_published":
            assert all(player.alive for player in state.players if player.id != "dead")
            publications.append(json.loads(json.dumps(payload["ballot_round"])))

    engine._run_public_deliberation_async = no_deliberation
    engine._parallel_reflection_async = no_reflection
    engine.gm = GM()
    engine._emit_event = capture_event

    await engine._run_roundtable_phase_async()

    expected_types = ["ordinary", "runoff"] if tie else ["ordinary"]
    assert [record["round_type"] for record in publications] == expected_types
    assert [
        record["round_type"] for record in state.ballot_round_history
    ] == expected_types
    public_json = json.dumps(publications).lower()
    assert all(
        term not in public_json
        for term in ("role", "provider-private", "prompt", "teammate")
    )
    assert sum(not player.alive for player in state.players if player.id != "dead") == 1
    for agent in agents:
        assert all(
            key not in agent.tool_context
            for key in (
                "active_ballot_round",
                "public_ballot_rounds",
                "vote_result",
                "ballot_action_invalid",
                "public_roundtable_transcript",
            )
        )


@pytest.mark.asyncio
async def test_public_ballot_context_cleanup_on_roundtable_error(state):
    agents = [BallotAgent(player) for player in state.alive_players]
    engine = engine_for(state, agents)

    async def no_deliberation():
        return []

    async def fail_collection(**_kwargs):
        for agent in agents:
            agent.tool_context["public_ballot_rounds"] = [{"public": "ephemeral"}]
        raise RuntimeError("provider-private failure")

    engine._run_public_deliberation_async = no_deliberation
    engine._collect_votes_parallel_async = fail_collection

    with pytest.raises(RuntimeError, match="provider-private failure"):
        await engine._run_roundtable_phase_async()

    assert all("public_ballot_rounds" not in agent.tool_context for agent in agents)
    assert "provider-private failure" not in json.dumps(state.ballot_round_history)


@pytest.mark.asyncio
async def test_empty_per_voter_target_set_fails_closed_without_indexing():
    state = GameState(day=9, phase=GamePhase.ROUNDTABLE)
    only_player = Player(id="only", name="Only", role=Role.FAITHFUL)
    state.players = [only_player]
    agent = BallotAgent(only_player)
    engine = engine_for(state, [agent])

    assert await engine._collect_votes_parallel_async(round_type="ordinary") == {}
    assert agent.calls == []
    assert "active_ballot_round" not in agent.tool_context

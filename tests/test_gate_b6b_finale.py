"""Gate B6b: authoritative UK S3 final-firepit state machine."""

import json
from copy import deepcopy

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    FinaleActionAuthority,
    FinaleActionKind,
    FinaleActionSubround,
    FinaleStatus,
    GameState,
    Player,
    TrustMatrix,
)
from src.traitorsim.events.projection import (
    build_projection_from_report,
    build_projection_from_state,
)
from src.traitorsim.mcp.game_tools import (
    cast_finale_banishment_vote,
    get_game_state,
    get_player_info,
    submit_finale_decision,
)


class FinaleAgent:
    def __init__(self, player, decisions=None, ballots=None, *, error=False):
        self.player = player
        self.decisions = list(decisions or [])
        self.ballots = list(ballots or [])
        self.error = error
        self.tool_context = {}
        self.calls = []

    async def decide_finale_end_banish_async(self, finale_round, allowed_options):
        self.calls.append(("decision", finale_round, tuple(allowed_options)))
        if self.error:
            raise RuntimeError("offline")
        return self.decisions.pop(0) if self.decisions else None

    async def cast_finale_banishment_vote_async(
        self, finale_round, subround, allowed_target_ids, public_rounds
    ):
        self.calls.append(
            (
                "ballot",
                finale_round,
                subround,
                tuple(allowed_target_ids),
                deepcopy(public_rounds),
            )
        )
        if self.error:
            raise RuntimeError("offline")
        return self.ballots.pop(0) if self.ballots else None


class QuietGM:
    async def announce_game_start_async(self, *args, **kwargs):
        return "start"

    async def announce_finale_async(self, *args, **kwargs):
        return "finale"


ROLES = [Role.TRAITOR, Role.FAITHFUL, Role.FAITHFUL, Role.FAITHFUL]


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


def install_action(
    state,
    voter_id,
    *,
    kind=FinaleActionKind.DECISION,
    subround=FinaleActionSubround.DECISION,
    options=("end", "banish"),
    targets=(),
):
    authority = FinaleActionAuthority(
        action_id=FinaleActionAuthority.stable_id(
            state.day, state.finale.round_number, kind, subround, voter_id
        ),
        kind=kind,
        day=state.day,
        finale_round=state.finale.round_number,
        subround=subround,
        eligible_voter_id=voter_id,
        allowed_options=tuple(options),
        allowed_target_ids=tuple(targets),
    )
    state.finale.active_action_authority = authority
    player = state.get_player(voter_id)
    return authority, {
        "player_id": voter_id,
        "player": player,
        "game_state": state,
        "active_finale_action": authority.to_context_dict(),
    }


@pytest.mark.parametrize("count", [2, 3, 4])
@pytest.mark.asyncio
async def test_entry_rosters_and_ended_reentry_is_idempotent(count):
    state = make_state(count)
    engine = make_engine(state)
    if count == 2:
        winner = await engine._run_final_firepit_async()
        assert winner in {Role.FAITHFUL, Role.TRAITOR}
        assert state.finale.status is FinaleStatus.ENDED
        assert state.finale.terminal_condition == "minimum_roster_reached"
        assert state.finale.decision_rounds == []
    else:
        for agent in engine.player_agents.values():
            agent.decisions = [{"decision": "end", "explanation": "I vote to end."}]
        winner = await engine._run_final_firepit_async()
    before = deepcopy(state.to_export_dict()["finale"])
    resumed = await engine._run_final_firepit_async()
    assert resumed is winner
    assert state.to_export_dict()["finale"] == before


@pytest.mark.asyncio
async def test_rejects_direct_and_malformed_entry_atomically():
    state = GameState(day=9, phase=GamePhase.FINAL_FIREPIT)
    state.players = [Player(f"p{i}", f"P{i}", ROLES[i]) for i in range(4)]
    engine = make_engine(state)
    before = deepcopy(state.to_export_dict())
    with pytest.raises(ValueError):
        await engine._run_final_firepit_async()
    assert state.to_export_dict() == before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "roles, expected",
    [
        ([Role.FAITHFUL] * 4, Role.FAITHFUL),
        ([Role.TRAITOR, Role.FAITHFUL, Role.FAITHFUL, Role.FAITHFUL], Role.TRAITOR),
    ],
)
async def test_unanimous_end_is_only_vote_terminal(roles, expected):
    state = make_state(4, roles)
    engine = make_engine(
        state,
        {
            f"p{i}": {"decisions": [{"decision": "end", "explanation": f"P{i} ends."}]}
            for i in range(4)
        },
    )
    assert await engine._run_final_firepit_async() is expected
    record = state.finale.decision_rounds[0]
    assert [entry["voter_id"] for entry in record["decisions"]] == [
        "p0",
        "p1",
        "p2",
        "p3",
    ]
    assert [entry["explanation"] for entry in record["decisions"]] == [
        f"P{i} ends." for i in range(4)
    ]
    assert state.finale.terminal_condition == "unanimous_end"


@pytest.mark.asyncio
async def test_banish_loop_fallbacks_hidden_role_and_minimum_end():
    state = make_state()
    scripts = {
        "p0": {
            "decisions": [{"decision": "banish", "explanation": "Continue."}],
            "ballots": [{"target_player_id": "p1", "explanation": "P1 concerns me."}],
        },
        "p1": {
            "decisions": [{"decision": "end", "explanation": "End."}],
            "ballots": [{"target_player_id": "p0", "explanation": "P0 concerns me."}],
        },
        "p2": {
            "decisions": [{"decision": "end", "explanation": "End."}],
            "ballots": [{"target_player_id": "p1", "explanation": "P1 concerns me."}],
        },
        "p3": {"error": True},
    }
    engine = make_engine(state, scripts)
    winner = await engine._run_final_firepit_async()
    assert winner in {Role.FAITHFUL, Role.TRAITOR}
    assert (
        len([r for r in state.finale.banishment_rounds if r["subround"] == "initial"])
        == 2
    )
    assert len(state.alive_players) == 2
    assert state.finale.terminal_condition == "minimum_roster_reached"
    assert all(
        len(r["ballots"]) == len(r["eligible_voter_ids"])
        for r in state.finale.banishment_rounds
    )
    final_ids = set(state.finale.banished_player_ids)
    assert final_ids.isdisjoint(state.publicly_revealed_role_ids)
    assert all(
        event.get("data", {}).get("role_revealed") is False
        for event in state.events
        if event["type"] == "FINALIST_BANISHED"
    )


@pytest.mark.asyncio
async def test_tie_runoff_constraints_publication_order_and_draw():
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
    # Stop after one banishment so this test can inspect the tied round in isolation.
    original = engine._terminate_finale

    def stop_after_banishment(condition):
        return original(condition)

    # Remaining cycle falls back and completes deterministically.
    await engine._run_final_firepit_async()
    initial, runoff = state.finale.banishment_rounds[:2]
    assert initial["subround"] == "initial"
    assert runoff["subround"] == "runoff"
    assert initial["highest_tied_ids"] == ["p0", "p1"]
    assert runoff["eligible_voter_ids"] == ["p2", "p3"]
    assert runoff["eligible_target_ids"] == ["p0", "p1"]
    assert runoff["draw"]["algorithm"] == "sha256"
    assert len(runoff["draw"]["digest"]) == 64
    runoff_calls = [
        c
        for a in engine.player_agents.values()
        for c in a.calls
        if c[0] == "ballot" and c[2] == "runoff"
    ]
    assert all(
        call[4] and call[4][-1]["subround"] == "initial" for call in runoff_calls
    )


@pytest.mark.asyncio
async def test_published_runoff_without_draw_rejects_instead_of_mutating_after_publication(
    monkeypatch,
):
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
    real_apply = engine._apply_finale_banishment

    def pause_before_liveness(_banished_id):
        raise RuntimeError("pause after published runoff")

    monkeypatch.setattr(engine, "_apply_finale_banishment", pause_before_liveness)
    with pytest.raises(RuntimeError, match="pause after published runoff"):
        await engine._run_final_firepit_async()

    runoff = state.finale.banishment_rounds[1]
    assert runoff["publication_complete"] is True
    assert runoff["draw"] is not None
    runoff["draw"] = None
    event_count = len(state.events)
    monkeypatch.setattr(engine, "_apply_finale_banishment", real_apply)

    with pytest.raises(ValueError, match="resume state"):
        await engine._run_final_firepit_async()
    assert runoff["draw"] is None
    assert len(state.events) == event_count
    assert all(player.alive for player in state.players)


@pytest.mark.asyncio
async def test_unique_runoff_leader_has_no_draw():
    state = make_state()
    scripts = {
        "p0": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [{"target_player_id": "p1", "explanation": "P1."}],
        },
        "p1": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [{"target_player_id": "p0", "explanation": "P0."}],
        },
        "p2": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [
                {"target_player_id": "p1", "explanation": "P1."},
                {"target_player_id": "p0", "explanation": "P0."},
            ],
        },
        "p3": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [
                {"target_player_id": "p0", "explanation": "P0."},
                {"target_player_id": "p0", "explanation": "P0."},
            ],
        },
    }
    await make_engine(state, scripts)._run_final_firepit_async()
    runoff = state.finale.banishment_rounds[1]
    assert runoff["highest_tied_ids"] == ["p0"]
    assert runoff["draw"] is None


@pytest.mark.asyncio
async def test_zero_eligible_runoff_voters_uses_recorded_draw():
    state = make_state(3)
    scripts = {
        "p0": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [{"target_player_id": "p1", "explanation": "P1."}],
        },
        "p1": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [{"target_player_id": "p2", "explanation": "P2."}],
        },
        "p2": {
            "decisions": [{"decision": "banish", "explanation": "Banish."}],
            "ballots": [{"target_player_id": "p0", "explanation": "P0."}],
        },
    }
    await make_engine(state, scripts)._run_final_firepit_async()
    runoff = state.finale.banishment_rounds[1]
    assert runoff["eligible_voter_ids"] == []
    assert runoff["ballots"] == []
    assert runoff["draw"]["candidate_order"] == ["p0", "p1", "p2"]


def activate_finale_for_tools(count=4):
    state = make_state(count)
    state.finale.status = FinaleStatus.ACTIVE
    state.finale.round_number = 1
    state.finale.entry_day = state.day
    state.finale.initial_roster_ids = sorted(
        player.id for player in state.alive_players
    )
    state.no_murder_final_transition.active = False
    return state


def test_finale_mcp_requires_host_authority_and_consumes_once():
    state = activate_finale_for_tools(3)
    player = state.get_player("p0")
    forged = {
        "player_id": "p0",
        "player": player,
        "game_state": state,
        "active_finale_action": {
            "action_id": "forged",
            "kind": "decision",
            "day": state.day,
            "finale_round": 1,
            "subround": "decision",
            "eligible_voter_id": "p0",
            "allowed_options": ["end", "banish"],
            "allowed_target_ids": [],
        },
    }
    good = {"finale_round": 1, "decision": "end", "explanation": "I vote to end."}
    assert submit_finale_decision(good, forged)["isError"]

    _, context = install_action(state, "p0")
    assert not submit_finale_decision(good, context).get("isError")
    assert state.finale.active_action_authority is None
    assert "active_finale_action" not in context
    assert submit_finale_decision(good, context)["isError"]
    assert "finale_action_result" not in context
    assert context["finale_action_invalid"] is True


def test_finale_context_must_exactly_equal_host_authority():
    mutations = {
        "action_id": "wrong",
        "day": 8,
        "finale_round": 2,
        "kind": "banishment",
        "subround": "initial",
        "eligible_voter_id": "p1",
        "allowed_options": ["banish", "end"],
        "allowed_target_ids": ["p1"],
    }
    args = {"finale_round": 1, "decision": "end", "explanation": "End."}
    for key, value in mutations.items():
        state = activate_finale_for_tools()
        _, context = install_action(state, "p0")
        context["active_finale_action"][key] = value
        assert submit_finale_decision(args, context)["isError"], key
        assert state.finale.active_action_authority is None
        assert context["finale_action_invalid"] is True


def test_finale_initial_ballot_exact_targets_and_invalid_first_poison():
    ballot = {
        "finale_round": 1,
        "subround": "initial",
        "target_player_id": "p1",
        "explanation": "Reason.",
    }
    state = activate_finale_for_tools()
    _, context = install_action(
        state,
        "p0",
        kind=FinaleActionKind.BANISHMENT,
        subround=FinaleActionSubround.INITIAL,
        options=(),
        targets=("p1", "p2", "p3"),
    )
    assert not cast_finale_banishment_vote(ballot, context).get("isError")
    assert cast_finale_banishment_vote(ballot, context)["isError"]

    for bad_targets, target in [
        (("p1", "p2", "p3", "outsider"), "p1"),
        (("p2", "p1", "p3"), "p1"),
        (("p1", "p2", "p3"), "outsider"),
    ]:
        state = activate_finale_for_tools()
        _, context = install_action(
            state,
            "p0",
            kind=FinaleActionKind.BANISHMENT,
            subround=FinaleActionSubround.INITIAL,
            options=(),
            targets=bad_targets,
        )
        bad = dict(ballot, target_player_id=target)
        assert cast_finale_banishment_vote(bad, context)["isError"]

    state = activate_finale_for_tools(3)
    _, context = install_action(
        state,
        "p0",
        kind=FinaleActionKind.BANISHMENT,
        subround=FinaleActionSubround.INITIAL,
        options=(),
        targets=("p1", "p2", "p3"),
    )
    assert cast_finale_banishment_vote(dict(ballot, target_player_id="p3"), context)[
        "isError"
    ]

    # A poisoned interaction cannot be repaired by replacing the advisory.
    _, replacement = install_action(
        state,
        "p0",
        kind=FinaleActionKind.BANISHMENT,
        subround=FinaleActionSubround.INITIAL,
        options=(),
        targets=("p1", "p2"),
    )
    context["active_finale_action"] = replacement["active_finale_action"]
    assert cast_finale_banishment_vote(ballot, context)["isError"]


def _publish_tied_initial(state, *, day=None, finale_round=1):
    state.finale.banishment_rounds.append(
        {
            "day": state.day if day is None else day,
            "finale_round": finale_round,
            "subround": "initial",
            "highest_tied_ids": ["p0", "p1"],
        }
    )


def test_finale_runoff_authority_rejects_tied_outsider_and_stale_state():
    ballot = {
        "finale_round": 1,
        "subround": "runoff",
        "target_player_id": "p0",
        "explanation": "Runoff.",
    }
    state = activate_finale_for_tools()
    _publish_tied_initial(state)
    _, context = install_action(
        state,
        "p2",
        kind=FinaleActionKind.BANISHMENT,
        subround=FinaleActionSubround.RUNOFF,
        options=(),
        targets=("p0", "p1"),
    )
    assert not cast_finale_banishment_vote(ballot, context).get("isError")

    state = activate_finale_for_tools()
    _publish_tied_initial(state)
    _, context = install_action(
        state,
        "p0",
        kind=FinaleActionKind.BANISHMENT,
        subround=FinaleActionSubround.RUNOFF,
        options=(),
        targets=("p0", "p1"),
    )
    assert cast_finale_banishment_vote(ballot, context)["isError"]

    state = activate_finale_for_tools(3)
    _publish_tied_initial(state)
    authority = FinaleActionAuthority(
        action_id=FinaleActionAuthority.stable_id(
            state.day,
            1,
            FinaleActionKind.BANISHMENT,
            FinaleActionSubround.RUNOFF,
            "outsider",
        ),
        kind=FinaleActionKind.BANISHMENT,
        day=state.day,
        finale_round=1,
        subround=FinaleActionSubround.RUNOFF,
        eligible_voter_id="outsider",
        allowed_target_ids=("p0", "p1"),
    )
    outsider = Player("outsider", "Outsider", Role.FAITHFUL)
    state.players.append(outsider)
    state.finale.active_action_authority = authority
    context = {
        "player_id": "outsider",
        "player": outsider,
        "game_state": state,
        "active_finale_action": authority.to_context_dict(),
    }
    assert cast_finale_banishment_vote(ballot, context)["isError"]

    for stale_day, stale_round in [(8, 1), (9, 0)]:
        state = activate_finale_for_tools()
        _publish_tied_initial(state, day=stale_day, finale_round=stale_round)
        _, context = install_action(
            state,
            "p2",
            kind=FinaleActionKind.BANISHMENT,
            subround=FinaleActionSubround.RUNOFF,
            options=(),
            targets=("p0", "p1"),
        )
        assert cast_finale_banishment_vote(ballot, context)["isError"]


class AuthorityObservingAgent(FinaleAgent):
    def __init__(self, player, mode):
        super().__init__(player)
        self.mode = mode

    async def decide_finale_end_banish_async(self, finale_round, allowed_options):
        authority = self.tool_context["game_state"].finale.active_action_authority
        assert isinstance(authority, FinaleActionAuthority)
        assert self.tool_context["active_finale_action"] == authority.to_context_dict()
        if self.mode == "exception":
            raise RuntimeError("agent exception")
        if self.mode == "fallback":
            return None
        if self.mode == "agent_error":
            return {"decision": "forged", "explanation": "Invalid."}
        if self.mode == "mcp_success":
            result = submit_finale_decision(
                {
                    "finale_round": finale_round,
                    "decision": "end",
                    "explanation": "MCP end.",
                },
                self.tool_context,
            )
            assert not result.get("isError")
            return None
        return {"decision": "end", "explanation": "Direct end."}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode, expected",
    [
        ("direct_success", "end"),
        ("mcp_success", "end"),
        ("agent_error", "banish"),
        ("fallback", "banish"),
        ("exception", "banish"),
    ],
)
async def test_engine_installs_exact_authority_and_clears_every_path(mode, expected):
    state = activate_finale_for_tools(3)
    engine = make_engine(state)
    player = state.get_player("p0")
    agent = AuthorityObservingAgent(player, mode)
    agent.tool_context = {
        "game_state": state,
        "player": player,
        "player_id": player.id,
    }
    engine.player_agents[player.id] = agent
    result = await engine._request_finale_decision(player, 1)
    assert result["decision"] == expected
    assert state.finale.active_action_authority is None
    assert not {
        "active_finale_action",
        "finale_action_result",
        "finale_action_invalid",
    }.intersection(agent.tool_context)


def test_active_authority_never_enters_public_exports_events_or_projections():
    state = activate_finale_for_tools(3)
    authority, context = install_action(state, "p0")
    token = authority.action_id
    export_text = json.dumps(state.to_export_dict(), sort_keys=True)
    public_tool_text = get_game_state({}, context)["content"][0]["text"]
    projection_text = build_projection_from_state(state, "s").model_dump_json()
    events_text = json.dumps(state.events, sort_keys=True)
    finale_text = json.dumps(state.finale.to_dict(), sort_keys=True)
    for public_text in (
        export_text,
        public_tool_text,
        projection_text,
        events_text,
        finale_text,
    ):
        assert token not in public_text
        assert "active_action_authority" not in public_text
        assert "active_finale_action" not in public_text


@pytest.mark.asyncio
async def test_outer_finale_exception_cleanup_clears_host_and_all_agent_state(
    monkeypatch,
):
    state = make_state(3)
    engine = make_engine(state)

    async def fail_after_install(player, round_number):
        authority = engine._set_finale_action_authority(
            kind=FinaleActionKind.DECISION,
            round_number=round_number,
            subround=FinaleActionSubround.DECISION,
            voter_id=player.id,
            allowed_options=("end", "banish"),
        )
        agent = engine.player_agents[player.id]
        agent.tool_context.update(
            {
                "active_finale_action": authority.to_context_dict(),
                "finale_action_result": {"decision": "end"},
                "finale_action_invalid": True,
                "public_finale_rounds": [],
            }
        )
        raise RuntimeError("outer failure")

    monkeypatch.setattr(engine, "_request_finale_decision", fail_after_install)
    with pytest.raises(RuntimeError, match="outer failure"):
        await engine._run_final_firepit_async()
    assert state.finale.active_action_authority is None
    for agent in engine.player_agents.values():
        assert not {
            "active_finale_action",
            "finale_action_result",
            "finale_action_invalid",
            "public_finale_rounds",
        }.intersection(agent.tool_context)


@pytest.mark.asyncio
async def test_visibility_json_roundtrip_reset_and_parity():
    state = make_state()
    ordinary = state.get_player("p3")
    ordinary.alive = False
    state.publicly_revealed_role_ids.add("p3")
    state.banished_players.append(ordinary.name)
    # Restore a valid three-person transition roster for finale resolution.
    state.no_murder_final_transition.surviving_roster_ids = ["p0", "p1", "p2"]
    state.no_murder_final_transition.observed_roster_ids = ["p0", "p1", "p2"]
    state.no_murder_final_transition.target_match = False
    engine = make_engine(state)
    for agent in engine.player_agents.values():
        agent.decisions = [{"decision": "banish", "explanation": "Continue."}]
    await engine._run_final_firepit_async()
    final_id = state.finale.banished_player_ids[0]
    info = json.loads(
        get_player_info({"player_id": final_id}, {"game_state": state})["content"][0][
            "text"
        ]
    )
    assert "role" not in info or info["role"] == "Unknown"
    live = build_projection_from_state(state, "s")
    assert next(p for p in live.players if p.id == final_id).role_visible is None
    assert (
        next(p for p in live.players if p.id == "p3").role_visible
        == ordinary.role.value
    )
    export = state.to_export_dict()
    assert export["players"][final_id]["role"] == state.get_player(final_id).role.value
    report = build_projection_from_report(export, "s")
    assert next(p for p in report.players if p.id == final_id).role_visible is None
    json.dumps(export)
    assert state.check_win_condition() is state.finale.winner
    state.reset_finale()
    assert state.finale.status is FinaleStatus.NOT_STARTED
    assert state.finale.decision_rounds == []

    parity = make_state(4)
    assert parity.check_win_condition() is None
    parity.get_player("p3").alive = False  # 1 traitor / 2 faithful is not terminal.
    assert parity.check_win_condition() is None


def test_timeout_is_unresolved_without_winner():
    state = GameState(day=21)
    state.mark_finale_unresolved("max_days_without_valid_end")
    assert state.finale.status is FinaleStatus.UNRESOLVED
    assert state.finale.winner is None
    assert state.check_win_condition() is None
    assert state.finale.unresolved_reason == "max_days_without_valid_end"


@pytest.mark.asyncio
async def test_run_game_transition_resolves_finale_and_skips_turret(monkeypatch):
    state = make_state(3)
    engine = make_engine(
        state,
        {
            pid: {"decisions": [{"decision": "end", "explanation": "End."}]}
            for pid in ["p0", "p1", "p2"]
        },
    )
    engine.config.max_days = 1
    state.day = 1
    state.no_murder_final_transition.entry_day = 1
    monkeypatch.setattr(engine, "_initialize_players", lambda: None)
    monkeypatch.setattr(engine, "_run_mission_phase_async", lambda: _done())
    monkeypatch.setattr(engine, "_run_social_phase_async", lambda: _done())
    monkeypatch.setattr(engine, "_run_roundtable_phase_async", lambda: _done())

    async def forbidden_turret():
        raise AssertionError("Turret must be skipped")

    monkeypatch.setattr(engine, "_run_turret_phase_async", forbidden_turret)
    assert await engine.run_game_async() == "TRAITOR"


async def _done():
    return None

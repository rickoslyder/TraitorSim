"""Focused Gate B2a tests for private Traitor knowledge and murder consensus."""

import json
from types import SimpleNamespace

import pytest

from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player
from src.traitorsim.mcp.game_tools import choose_murder_victim, get_game_state


def make_state() -> GameState:
    state = GameState(day=4)
    state.players = [
        Player(id="traitor_b", name="Bea", role=Role.TRAITOR),
        Player(id="faithful_a", name="Ada", role=Role.FAITHFUL),
        Player(id="traitor_a", name="Alex", role=Role.TRAITOR),
        Player(id="traitor_dead", name="Drew", role=Role.TRAITOR, alive=False),
        Player(id="faithful_b", name="Ben", role=Role.FAITHFUL),
        Player(id="faithful_c", name="Cy", role=Role.FAITHFUL),
    ]
    return state


def decode_tool(result):
    return json.loads(result["content"][0]["text"])


def test_authoritative_private_knowledge_is_viewer_bounded_and_live():
    state = make_state()

    faithful = state.private_knowledge_for("faithful_a")
    assert faithful == {
        "own_role": {"id": "faithful_a", "name": "Ada", "role": "faithful"}
    }
    assert "traitor" not in json.dumps(faithful["own_role"]["name"])

    traitor = state.private_knowledge_for("traitor_a")
    assert traitor["own_role"]["role"] == "traitor"
    assert traitor["living_traitor_teammates"] == [{"id": "traitor_b", "name": "Bea"}]
    assert "traitor_dead" not in json.dumps(traitor)
    assert state.private_knowledge_for("not_a_player") == {}

    # The view is derived, so a later role/alive change is reflected immediately.
    state.get_player("faithful_b").role = Role.TRAITOR
    assert state.private_knowledge_for("traitor_a")["living_traitor_teammates"] == [
        {"id": "faithful_b", "name": "Ben"},
        {"id": "traitor_b", "name": "Bea"},
    ]


def test_private_system_prompt_discloses_teammates_only_to_traitors():
    state = make_state()
    traitor_prompt = PlayerAgentSDK(
        state.get_player("traitor_a"), state
    )._get_system_prompt()
    faithful_prompt = PlayerAgentSDK(
        state.get_player("faithful_a"), state
    )._get_system_prompt()

    assert "Living Traitor Teammates" in traitor_prompt
    assert "traitor_b" in traitor_prompt
    assert "Bea" in traitor_prompt
    assert "traitor_dead" not in traitor_prompt
    assert "Living Traitor Teammates" not in faithful_prompt
    assert "traitor_b" not in faithful_prompt
    assert "Bea" not in faithful_prompt


def test_mcp_game_state_uses_same_private_knowledge_boundary():
    state = make_state()

    traitor_view = decode_tool(
        get_game_state({}, {"game_state": state, "player_id": "traitor_a"})
    )
    faithful_view = decode_tool(
        get_game_state({}, {"game_state": state, "player_id": "faithful_a"})
    )
    unknown_view = decode_tool(
        get_game_state({}, {"game_state": state, "player_id": "unknown"})
    )

    assert traitor_view["private_knowledge"]["living_traitor_teammates"] == [
        {"id": "traitor_b", "name": "Bea"}
    ]
    assert faithful_view["private_knowledge"]["own_role"]["role"] == "faithful"
    assert "living_traitor_teammates" not in faithful_view["private_knowledge"]
    assert unknown_view["private_knowledge"] == {}
    assert all("role" not in player for player in faithful_view["alive_players"])


def test_mcp_murder_tool_enforces_active_allowed_targets():
    state = make_state()
    context = {
        "game_state": state,
        "player": state.get_player("traitor_a"),
        "allowed_murder_target_ids": {"faithful_a"},
    }

    result = choose_murder_victim(
        {"victim_player_id": "faithful_b", "reasoning": "Outside list"}, context
    )

    assert result["isError"] is True
    assert "active allowed-target set" in result["content"][0]["text"]
    assert "murder_choice" not in context


class FakeTraitorAgent:
    def __init__(self, player, proposal=None, reasoning="reason", error=None):
        self.player = player
        self.proposal = proposal
        self.reasoning = reasoning
        self.error = error
        self.calls = []
        self.tool_context = {}

    async def choose_murder_victim_async(
        self, allowed_target_ids=None, prior_proposals=None
    ):
        self.calls.append(
            {
                "allowed_target_ids": list(allowed_target_ids or []),
                "prior_proposals": list(prior_proposals or []),
            }
        )
        if self.error:
            raise self.error
        if self.proposal is not None:
            self.tool_context["murder_choice"] = {
                "victim": self.proposal,
                "reasoning": self.reasoning,
            }
        return self.proposal


def make_engine(state, proposals, *, death_list=None):
    engine = GameEngineAsync(
        GameConfig(
            total_players=len(state.players),
            num_traitors=3,
            enable_event_log=False,
            enable_death_list=death_list is not None,
            voice_mode="disabled",
        )
    )
    engine.game_state = state
    agents = {}
    for player in state.players:
        proposal = proposals.get(player.id)
        if isinstance(proposal, BaseException):
            agent = FakeTraitorAgent(player, error=proposal)
        else:
            agent = FakeTraitorAgent(player, proposal=proposal)
        agents[player.id] = agent
    engine.player_agents = agents
    if death_list is not None:

        async def fixed_death_list(_faithful):
            return list(death_list)

        engine._create_death_list_async = fixed_death_list
    return engine


@pytest.mark.asyncio
async def test_all_living_traitors_propose_once_in_stable_conference_order_and_majority_wins():
    state = make_state()
    engine = make_engine(
        state,
        {
            "traitor_a": "faithful_b",
            "traitor_b": "faithful_b",
        },
    )

    await engine._run_turret_phase_async()

    a = engine.player_agents["traitor_a"]
    b = engine.player_agents["traitor_b"]
    assert len(a.calls) == len(b.calls) == 1
    assert a.calls[0]["prior_proposals"] == []
    assert b.calls[0]["prior_proposals"] == [
        {
            "proposer_id": "traitor_a",
            "target_id": "faithful_b",
            "reasoning": "reason",
            "status": "valid",
        }
    ]
    assert state.last_murder_victim == "Ben"
    assert state.murder_decision_history[-1]["living_traitor_proposer_ids"] == [
        "traitor_a",
        "traitor_b",
    ]
    assert state.murder_decision_history[-1]["resolution_method"] == "proposal_count"


@pytest.mark.asyncio
async def test_majority_proposal_wins_over_dissent():
    state = make_state()
    state.get_player("traitor_dead").alive = True
    engine = make_engine(
        state,
        {
            "traitor_a": "faithful_b",
            "traitor_b": "faithful_b",
            "traitor_dead": "faithful_a",
        },
    )

    await engine._run_turret_phase_async()

    assert state.last_murder_victim == "Ben"
    assert state.murder_decision_history[-1]["selected_target_id"] == "faithful_b"
    assert all(
        len(engine.player_agents[player_id].calls) == 1
        for player_id in ("traitor_a", "traitor_b", "traitor_dead")
    )


@pytest.mark.asyncio
async def test_count_tie_uses_social_influence_then_stable_id():
    state = make_state()
    state.get_player("faithful_a").stats["social_influence"] = 0.8
    state.get_player("faithful_b").stats["social_influence"] = 0.9
    engine = make_engine(state, {"traitor_a": "faithful_a", "traitor_b": "faithful_b"})

    await engine._run_turret_phase_async()
    assert state.last_murder_victim == "Ben"
    assert state.murder_decision_history[-1]["resolution_method"] == (
        "proposal_count_then_social_influence_then_player_id"
    )

    state = make_state()
    state.get_player("faithful_a").stats["social_influence"] = 0.9
    state.get_player("faithful_b").stats["social_influence"] = 0.9
    engine = make_engine(state, {"traitor_a": "faithful_b", "traitor_b": "faithful_a"})
    await engine._run_turret_phase_async()
    assert state.last_murder_victim == "Ada"


@pytest.mark.asyncio
async def test_all_invalid_missing_or_error_falls_back_deterministically():
    state = make_state()
    state.get_player("faithful_a").stats["social_influence"] = 0.7
    state.get_player("faithful_b").stats["social_influence"] = 0.95
    state.get_player("faithful_c").stats["social_influence"] = 0.95
    engine = make_engine(
        state,
        {"traitor_a": "traitor_dead", "traitor_b": RuntimeError("offline fake")},
    )

    await engine._run_turret_phase_async()

    assert state.last_murder_victim == "Ben"
    decision = state.murder_decision_history[-1]
    assert [proposal["status"] for proposal in decision["proposals"]] == [
        "invalid",
        "error",
    ]
    assert decision["resolution_method"] == (
        "all_invalid_fallback_social_influence_then_player_id"
    )


@pytest.mark.asyncio
async def test_death_list_is_authoritative_without_random_repair(monkeypatch):
    state = make_state()
    monkeypatch.setattr(
        "src.traitorsim.core.game_engine_async.random.choice",
        lambda *_args, **_kwargs: pytest.fail("murder resolution used randomness"),
    )
    state.get_player("faithful_a").stats["social_influence"] = 0.6
    state.get_player("faithful_c").stats["social_influence"] = 0.9
    engine = make_engine(
        state,
        {"traitor_a": "faithful_b", "traitor_b": "faithful_b"},
        death_list=["faithful_a", "faithful_c"],
    )

    await engine._run_turret_phase_async()

    assert state.last_murder_victim == "Cy"
    assert state.murder_decision_history[-1]["eligible_target_ids"] == [
        "faithful_a",
        "faithful_c",
    ]
    for traitor_id in ("traitor_a", "traitor_b"):
        assert engine.player_agents[traitor_id].calls[0]["allowed_target_ids"] == [
            "faithful_a",
            "faithful_c",
        ]


@pytest.mark.asyncio
async def test_single_surviving_traitor_uses_common_resolver():
    state = make_state()
    state.get_player("traitor_b").alive = False
    engine = make_engine(state, {"traitor_a": "faithful_c"})

    await engine._run_turret_phase_async()

    assert len(engine.player_agents["traitor_a"].calls) == 1
    decision = state.murder_decision_history[-1]
    assert decision["living_traitor_proposer_ids"] == ["traitor_a"]
    assert decision["selected_target_id"] == "faithful_c"
    assert decision["resolution_method"] == "proposal_count"


@pytest.mark.asyncio
async def test_no_eligible_target_records_null_and_returns_safely():
    state = make_state()
    for player in state.players:
        if player.role == Role.FAITHFUL:
            player.alive = False
    engine = make_engine(state, {"traitor_a": None, "traitor_b": None})

    await engine._run_turret_phase_async()

    assert state.last_murder_victim is None
    decision = state.murder_decision_history[-1]
    assert decision["eligible_target_ids"] == []
    assert decision["selected_target_id"] is None
    assert decision["resolution_method"] == "no_eligible_targets"
    assert engine.player_agents["traitor_a"].calls == []
    assert engine.player_agents["traitor_b"].calls == []


@pytest.mark.asyncio
async def test_private_history_has_all_proposals_without_public_identity_leak():
    state = make_state()
    engine = make_engine(state, {"traitor_a": "faithful_a", "traitor_b": "faithful_a"})
    public_messages = []
    engine.logger = SimpleNamespace(
        info=lambda message: public_messages.append(str(message)),
        warning=lambda message: public_messages.append(str(message)),
        error=lambda message: public_messages.append(str(message)),
    )

    await engine._run_turret_phase_async()

    decision = state.murder_decision_history[-1]
    assert decision == {
        "day": 4,
        "living_traitor_proposer_ids": ["traitor_a", "traitor_b"],
        "proposals": [
            {
                "proposer_id": "traitor_a",
                "target_id": "faithful_a",
                "reasoning": "reason",
                "status": "valid",
            },
            {
                "proposer_id": "traitor_b",
                "target_id": "faithful_a",
                "reasoning": "reason",
                "status": "valid",
            },
        ],
        "eligible_target_ids": ["faithful_a", "faithful_b", "faithful_c"],
        "selected_target_id": "faithful_a",
        "resolution_method": "proposal_count",
    }
    public_text = "\n".join(public_messages)
    assert "traitor_a" not in public_text
    assert "traitor_b" not in public_text
    assert "Alex" not in public_text
    assert "Bea" not in public_text
    assert "Traitors murdered: Ada" in public_text

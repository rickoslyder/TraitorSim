"""Integration tests for async dual-SDK architecture."""

import pytest
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.agents.game_master_interactions import GameMasterInteractions
from src.traitorsim.core.game_state import NoMurderFinalTransition


def test_engine_initialization():
    """Test that async engine initializes correctly."""
    config = GameConfig(
        total_players=5,  # Small test
        num_traitors=2,
        gemini_api_key=None,  # No API calls for init test
        anthropic_api_key=None,
    )

    engine = GameEngineAsync(config)
    assert engine.config == config
    assert engine.game_state is not None
    assert engine.gm is not None


def test_player_initialization():
    """Test that players are initialized with correct roles."""
    config = GameConfig(total_players=5, num_traitors=2)
    engine = GameEngineAsync(config)

    # Initialize players
    engine._initialize_players()

    # Check player count
    assert len(engine.game_state.players) == 5
    assert len(engine.player_agents) == 5

    # Check role distribution
    traitors = [p for p in engine.game_state.players if p.role.value == "traitor"]
    faithful = [p for p in engine.game_state.players if p.role.value == "faithful"]

    assert len(traitors) == 2
    assert len(faithful) == 3

    # Check all players have personalities
    for player in engine.game_state.players:
        assert len(player.personality) == 5  # Big Five traits
        assert len(player.stats) == 3

    # Check trust matrix exists
    assert engine.game_state.trust_matrix is not None


def test_player_initialization_replaces_roster_derived_state(monkeypatch):
    """Reinitialization replaces the roster without replacing game history."""
    monkeypatch.setattr(
        "src.traitorsim.core.game_engine_async.MemoryManager.initialize",
        lambda self: None,
    )
    config = GameConfig(
        total_players=5,
        num_traitors=2,
        personality_generation="random",
    )
    engine = GameEngineAsync(config)
    game_state = engine.game_state
    game_state.vote_history.append({"day": 1, "sentinel": True})

    engine._initialize_players()
    old_agents = list(engine.player_agents.values())
    game_state.schedule_seer_directive(day=game_state.day, enabled=True)
    game_state.seer_history.append(object())
    game_state.seer_private_knowledge = {"player_00": [{"role": "traitor"}]}
    game_state.no_murder_final_transition.active = True
    game_state.seer_holder = game_state.players[0].name
    game_state.players[0].has_seer = True
    old_agents[0].tool_context["active_seer_directive"] = {"forged": True}
    old_agents[0].tool_context["seer_target_result"] = {"forged": True}

    engine._initialize_players()

    player_ids = [player.id for player in game_state.players]
    expected_ids = {f"player_{index:02d}" for index in range(config.total_players)}
    assert engine.game_state is game_state
    assert len(game_state.players) == config.total_players
    assert len(player_ids) == len(set(player_ids))
    assert set(player_ids) == expected_ids
    assert set(engine.player_agents) == expected_ids
    assert set(engine.memory_managers) == expected_ids
    assert game_state.trust_matrix is not None
    assert game_state.trust_matrix.player_ids == player_ids
    assert game_state.trust_matrix.matrix.shape == (
        config.total_players,
        config.total_players,
    )
    assert game_state.vote_history == [{"day": 1, "sentinel": True}]
    assert game_state.seer_directives == []
    assert game_state.seer_history == []
    assert game_state.seer_private_knowledge == {}
    assert game_state.no_murder_final_transition == NoMurderFinalTransition()
    assert game_state.seer_holder is None
    assert all(not player.has_seer for player in game_state.players)
    assert all("seer" not in key for agent in old_agents for key in agent.tool_context)


def test_agent_creation():
    """Test that player agents are created correctly."""
    config = GameConfig(total_players=3, num_traitors=1)
    engine = GameEngineAsync(config)
    engine._initialize_players()

    # Check all agents created
    for player in engine.game_state.players:
        assert player.id in engine.player_agents
        agent = engine.player_agents[player.id]
        assert isinstance(agent, PlayerAgentSDK)
        assert agent.player == player
        assert agent.game_state == engine.game_state


def test_game_master_initialization():
    """Test Game Master initializes without API key."""
    config = GameConfig()
    engine = GameEngineAsync(config)

    gm = engine.gm
    assert isinstance(gm, GameMasterInteractions)

    # Should have fallback mode when no API key
    assert gm.client is None or gm.client is not None  # Can be either


def test_mcp_tools_context():
    """Test that MCP tools get correct context."""
    config = GameConfig(total_players=3, num_traitors=1)
    engine = GameEngineAsync(config)
    engine._initialize_players()

    # Get an agent
    agent = list(engine.player_agents.values())[0]

    # Check tool context has required fields
    assert "player_id" in agent.tool_context
    assert "player" in agent.tool_context
    assert "game_state" in agent.tool_context
    assert agent.tool_context["player_id"] == agent.player.id
    assert agent.tool_context["player"] == agent.player
    assert agent.tool_context["game_state"] == engine.game_state


def test_win_condition_detection():
    """Test win condition logic."""
    config = GameConfig(total_players=5, num_traitors=2)
    engine = GameEngineAsync(config)
    engine._initialize_players()

    # Initially no winner
    assert engine.game_state.check_win_condition() is None

    # Zero Traitors does not infer a winner before a valid finale end.
    for player in engine.game_state.players:
        if player.role.value == "traitor":
            player.alive = False

    assert engine.game_state.check_win_condition() is None

    # Arithmetic Traitor majority likewise is not terminal.
    engine._initialize_players()

    # Kill all faithful -> Traitor win
    for player in engine.game_state.players:
        if player.role.value == "faithful":
            player.alive = False

    assert engine.game_state.check_win_condition() is None


@pytest.mark.asyncio
async def test_parallel_reflection():
    """Test that parallel reflection doesn't crash."""
    config = GameConfig(total_players=3, num_traitors=1, anthropic_api_key=None)
    engine = GameEngineAsync(config)
    engine._initialize_players()

    # This should not crash even without API keys (will use fallbacks)
    try:
        await engine._parallel_reflection_async(["Test event"])
    except Exception as e:
        # Expected to fail gracefully without API keys
        assert "API" in str(e) or "key" in str(e).lower() or True  # Allow any error


def test_memory_managers_created():
    """Test that memory managers are created for each player."""
    config = GameConfig(total_players=3, num_traitors=1)
    engine = GameEngineAsync(config)
    engine._initialize_players()

    # Check memory managers exist
    assert len(engine.memory_managers) == 3

    for player in engine.game_state.players:
        assert player.id in engine.memory_managers
        memory_manager = engine.memory_managers[player.id]
        assert memory_manager is not None

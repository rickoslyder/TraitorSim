"""SDK-compatible MCP tool wrappers for Claude Agent SDK.

This module wraps the game tools with the @tool decorator to make them
compatible with the Claude Agent SDK's create_sdk_mcp_server() function.

The tools are created dynamically with game context injected via closures.
"""

import copy
from typing import Dict, Any, List
from claude_agent_sdk import tool, SdkMcpTool, create_sdk_mcp_server

from . import game_tools


def _input_schema(tool_name: str) -> Dict[str, Any]:
    """Return the full JSON Schema object for a player tool.

    ``claude_agent_sdk`` only forwards a dict ``input_schema`` unchanged when it
    is a complete JSON Schema object (top-level ``"type"`` and
    ``"properties"``).  A bare ``{param: {...}}`` mapping is instead treated as
    ``{param: python_type}`` and every parameter is sent to the model as a
    required ``string`` -- losing arrays, integers, numbers, booleans, enums and
    length bounds.  ``game_tools.TOOL_DEFINITIONS`` is the single source of the
    typed contract; each tool gets its own copy so the SDK cannot alias them.
    """
    schema = copy.deepcopy(game_tools.TOOL_DEFINITIONS[tool_name]["parameters"])
    assert schema.get("type") == "object" and "properties" in schema, tool_name
    return schema


def create_game_tools_for_player(context: Dict[str, Any]) -> List[SdkMcpTool]:
    """Create SDK-compatible tools with game context injected.

    Args:
        context: Game context containing player_id, game_state, etc.

    Returns:
        List of SdkMcpTool instances ready for use with create_sdk_mcp_server()
    """

    @tool(
        "submit_finale_decision",
        "Vote publicly to end or banish at the final firepit",
        _input_schema("submit_finale_decision"),
    )
    async def submit_finale_decision_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        return game_tools.submit_finale_decision(args, context)

    @tool(
        "cast_finale_banishment_vote",
        "Cast the active private final-firepit banishment ballot",
        _input_schema("cast_finale_banishment_vote"),
    )
    async def cast_finale_banishment_vote_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        return game_tools.cast_finale_banishment_vote(args, context)

    @tool(
        "choose_seer_target",
        "Privately select the eligible target for the active Seer use",
        _input_schema("choose_seer_target"),
    )
    async def choose_seer_target_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        return game_tools.choose_seer_target(args, context)

    @tool(
        "decide_recruitment",
        "Privately accept or decline the active recruitment offer",
        _input_schema("decide_recruitment"),
    )
    async def decide_recruitment_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        """Record a private recruitment decision (SDK-wrapped)."""
        return game_tools.decide_recruitment(args, context)

    @tool(
        "decide_pardon",
        "Privately use or decline your pardon on today's banishment",
        _input_schema("decide_pardon"),
    )
    async def decide_pardon_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        """Record a private pardon decision (SDK-wrapped)."""
        return game_tools.decide_pardon(args, context)

    @tool(
        "decide_shield_disclosure",
        "Decide whether to keep your secret Shield quiet, tell a few players, or announce it",
        _input_schema("decide_shield_disclosure"),
    )
    async def decide_shield_disclosure_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        """Record a private Shield disclosure decision (SDK-wrapped)."""
        return game_tools.decide_shield_disclosure(args, context)

    @tool(
        "make_public_roundtable_statement",
        "Make the requested public Round Table accusation or defence",
        _input_schema("make_public_roundtable_statement"),
    )
    async def make_public_roundtable_statement_sdk(
        args: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Make a public Round Table statement (SDK-wrapped)."""
        return game_tools.make_public_roundtable_statement(args, context)

    # Tool 1: Get game state
    @tool(
        "get_game_state",
        "Get current game information (day, phase, alive players, prize pot)",
        _input_schema("get_game_state"),
    )
    async def get_game_state_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        """Get game state (SDK-wrapped)."""
        return game_tools.get_game_state(args, context)

    # Tool 2: Get my suspicions
    @tool(
        "get_my_suspicions",
        "Read your current suspicion scores for all other players",
        _input_schema("get_my_suspicions"),
    )
    async def get_my_suspicions_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        """Get suspicions (SDK-wrapped)."""
        return game_tools.get_my_suspicions(args, context)

    # Tool 3: Cast vote
    @tool(
        "cast_vote",
        "Submit your vote to banish a player at Round Table",
        _input_schema("cast_vote"),
    )
    async def cast_vote_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        """Cast vote (SDK-wrapped)."""
        return game_tools.cast_vote(args, context)

    # Tool 4: Choose murder victim (Traitors only)
    @tool(
        "choose_murder_victim",
        "Choose which Faithful to murder tonight (Traitors only)",
        _input_schema("choose_murder_victim"),
    )
    async def choose_murder_victim_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        """Choose murder victim (SDK-wrapped)."""
        return game_tools.choose_murder_victim(args, context)

    # Tool 5: Update suspicion
    @tool(
        "update_suspicion",
        "Update your suspicion score for another player",
        _input_schema("update_suspicion"),
    )
    async def update_suspicion_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        """Update suspicion (SDK-wrapped)."""
        return game_tools.update_suspicion(args, context)

    # Tool 6: Get player info
    @tool(
        "get_player_info",
        "Query stats and publicly known information about a player",
        _input_schema("get_player_info"),
    )
    async def get_player_info_sdk(args: Dict[str, Any]) -> Dict[str, Any]:
        """Get player info (SDK-wrapped)."""
        return game_tools.get_player_info(args, context)

    # Return list of tools
    return [
        submit_finale_decision_sdk,
        cast_finale_banishment_vote_sdk,
        choose_seer_target_sdk,
        decide_recruitment_sdk,
        decide_pardon_sdk,
        decide_shield_disclosure_sdk,
        make_public_roundtable_statement_sdk,
        get_game_state_sdk,
        get_my_suspicions_sdk,
        cast_vote_sdk,
        choose_murder_victim_sdk,
        update_suspicion_sdk,
        get_player_info_sdk,
    ]


def create_game_mcp_server(player_id: str, game_state: Any, memory_manager: Any = None):
    """Create MCP server config for a specific player.

    Args:
        player_id: Player's ID
        game_state: Current game state
        memory_manager: Optional memory manager

    Returns:
        McpSdkServerConfig ready for ClaudeAgentOptions
    """
    # Build context
    player = game_state.get_player(player_id)
    context = {
        "player_id": player_id,
        "player": player,
        "game_state": game_state,
        "memory_manager": memory_manager,
    }

    # Create tools with context injected
    tools = create_game_tools_for_player(context)

    # Create and return MCP server config
    return create_sdk_mcp_server(
        name=f"traitorsim_game_{player_id}",
        version="1.0.0",
        tools=tools,
    )

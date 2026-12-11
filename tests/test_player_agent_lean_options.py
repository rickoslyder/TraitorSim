"""L1: player SDK queries must not load the Claude Code harness.

Offline only: inspects ClaudeAgentOptions and the CLI command the SDK would
build; no model is called.
"""

from __future__ import annotations

from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

from src.traitorsim.agents.player_agent_sdk import (
    PLAYER_GAME_TOOL_NAMES,
    PLAYER_MCP_SERVER_NAME,
    PlayerAgentSDK,
)
from src.traitorsim.mcp.sdk_tools import create_game_tools_for_player
from tests.test_us_s5_accomplice_and_pardon_p4f import _nb_engine


def _agent(pid: str = "p01") -> PlayerAgentSDK:
    engine = _nb_engine(day=3)
    state = engine.game_state
    return PlayerAgentSDK(state.get_player(pid), state, config=engine.config)


def test_player_options_load_no_builtin_tools_or_settings() -> None:
    opts = _agent()._build_options(model="claude-haiku-5-5")
    assert opts.tools == []
    assert opts.setting_sources == []
    assert opts.strict_mcp_config is True
    assert opts.plugins == []
    assert not opts.skills
    assert not opts.hooks
    assert not opts.agents
    assert "disable-slash-commands" in opts.extra_args
    assert opts.env.get("ENABLE_TOOL_SEARCH") == "false"


def test_player_options_keep_game_contract() -> None:
    agent = _agent()
    opts = agent._build_options(model="claude-haiku-5-5")
    assert opts.model == "claude-haiku-5-5"
    assert opts.max_turns == 10
    assert opts.system_prompt == agent._get_system_prompt()
    assert set(opts.mcp_servers) == {PLAYER_MCP_SERVER_NAME}
    assert opts.mcp_servers[PLAYER_MCP_SERVER_NAME]["type"] == "sdk"


def test_allowed_tools_are_sdk_qualified_and_match_registered_tools() -> None:
    agent = _agent()
    opts = agent._build_options()
    registered = {t.name for t in create_game_tools_for_player(agent.tool_context)}
    assert set(PLAYER_GAME_TOOL_NAMES) == registered
    assert set(opts.allowed_tools) == {
        f"mcp__{PLAYER_MCP_SERVER_NAME}__{name}" for name in registered
    }
    # Only game tools are allowed; no built-ins sneak in.
    assert all(t.startswith("mcp__game__") for t in opts.allowed_tools)


def _flag(cmd: list, name: str) -> str:
    """Value of a CLI flag in either ``--x v`` or ``--x=v`` form (SDK >=0.2.19x)."""
    for i, tok in enumerate(cmd):
        if tok == name:
            return cmd[i + 1]
        if tok.startswith(name + "="):
            return tok[len(name) + 1:]
    raise AssertionError(f"{name} not in command")


def test_cli_command_disables_harness() -> None:
    opts = _agent()._build_options(model="claude-haiku-5-5")
    opts.cli_path = "/nonexistent/claude"  # command is only built, never run
    cmd = SubprocessCLITransport(prompt="x", options=opts)._build_command()
    assert _flag(cmd, "--tools") == ""
    assert "--setting-sources=" in cmd
    assert "--strict-mcp-config" in cmd
    assert "--disable-slash-commands" in cmd
    allowed = _flag(cmd, "--allowedTools").split(",")
    assert "mcp__game__cast_vote" in allowed


def test_options_are_independent_per_call() -> None:
    agent = _agent()
    a, b = agent._build_options(), agent._build_options()
    a.env["X"] = "1"
    a.extra_args["y"] = None
    assert "X" not in b.env and "y" not in b.extra_args

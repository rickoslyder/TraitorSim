"""Claude Agent SDK-based player agent for TraitorSim.

This module uses the proper Claude Agent SDK with MCP tools for
autonomous, structured decision-making.

Training Data Integration:
    The agent uses training data extracted from The Traitors UK Season 1
    to provide realistic behavioral patterns:
    - Phase-appropriate behavior guidance
    - Personality-modulated strategy recommendations
    - Emotional reactions based on real player patterns
    - Dialogue suggestions matching context and role

Voice Integration:
    The player agent can optionally emit confessional voice events
    when making decisions (voting, murder selection). This captures
    the agent's private reasoning for episode mode playback.

    Example:
        from traitorsim.voice import create_voice_emitter, VoiceMode

        voice_emitter = create_voice_emitter(mode=VoiceMode.EPISODE)
        agent = PlayerAgentSDK(player, game_state, voice_emitter=voice_emitter)
"""

import json
import os
import tempfile
from contextlib import contextmanager
from typing import Dict, Any, Optional, List, TYPE_CHECKING
from dataclasses import dataclass

from claude_agent_sdk import query, ClaudeAgentOptions, ResultMessage
from claude_agent_sdk import AssistantMessage, ThinkingBlock

# Proposed by Richard (2026-12-08): set out a Traitor's ballot options and the
# social cost of each, without recommending one.
TRAITOR_BALLOT_OPTIONS = (
    "**Your options as a Traitor** (private; never say this aloud): You can vote "
    "for a fellow Traitor. If they survive and don't understand or accept your "
    "reasons, it can cause acrimony and cost you their trust. You can vote for a "
    "Faithful when the fingers point at a fellow Traitor, but that may make you "
    "look suspicious, especially if the Faithfuls have swung as a group onto "
    "someone. Weigh how each choice will look once the banished player's role is "
    "revealed and everyone sees how you voted."
)

# TonT A/B/C (2026-12-13): Traitors read "don't vote as a bloc" as "never vote
# for a teammate" (1% vs 25% on the show). Shown only when the room is landing
# on a living teammate; enabled by TRAITORSIM_TRAITOR_BALLOT_OPTIONS=nudge.
TRAITOR_ROOM_ON_TEAMMATE = (
    "**The room is landing on your fellow Traitor {name}** (private; never say "
    "this aloud). Voting for a teammate is allowed. On the show, Traitors often "
    "vote with the room here: if {name} is banished anyway, a vote to save them "
    "is on the record against you once their role is revealed, while a vote "
    "with the room protects you for the rest of the game."
)

from ..core.game_state import Player, GameState, turret_known_shield_holders
from ..core.config import GameConfig
from ..memory.memory_manager import MemoryManager
from ..world.bible import (
    location_phrase,
    overlay_for_config,
    player_world_brief_for_config,
)
from ..core.deliberation import (
    BALLOT_INDEPENDENCE,
    BALLOT_SPEECH_STYLE,
    PUBLIC_SPEECH_RULES,
    TABLE_TEXTURE,
    TURN_BUDGETS,
    TURN_STYLE,
)
from ..world.decision_briefs import (
    mechanics_for_config,
    pardon_brief,
    recruitment_offer_brief,
    role_goal_text,
)

if TYPE_CHECKING:
    from ..voice.voice_emitter import VoiceEmitter


# Model provider configuration
#
# IMPORTANT: Anthropic uses CLAUDE_CODE_OAUTH_TOKEN for authentication (not ANTHROPIC_API_KEY)
# Z.AI requires ANTHROPIC_API_KEY to be set with the ZAI_API_KEY value
MODEL_PROVIDER_CONFIG = {
    "anthropic": {
        "base_url": None,  # Use default Anthropic URL
        "auth_env": "CLAUDE_CODE_OAUTH_TOKEN",  # SDK uses OAuth token
        "model_map": {
            # Direct model names - no mapping needed
        },
    },
    "zai": {
        "base_url": "https://api.z.ai/api/anthropic",
        "auth_env": "ZAI_API_KEY",  # Z.AI uses its own API key
        "model_map": {
            # Z.AI GLM models that map to Claude equivalents
            "GLM-4.7": "GLM-4.7",  # Maps to Opus-level
            "GLM-4.5-Air": "GLM-4.5-Air",  # Maps to Haiku-level
            # Also accept Claude model names (Z.AI handles mapping internally)
            "claude-opus-4-5-20251101": "GLM-4.7",
            "claude-sonnet-4-5-20250929": "GLM-4.7",
            "claude-haiku-3-5-20241022": "GLM-4.5-Air",
        },
    },
}

# In-process MCP server key for player game tools. The SDK exposes its tools
# to the model as ``mcp__<server>__<tool>``.
PLAYER_MCP_SERVER_NAME = "game"

# Game tool names registered by ``mcp.sdk_tools.create_game_tools_for_player``.
PLAYER_GAME_TOOL_NAMES = (
    "get_game_state",
    "get_my_suspicions",
    "make_public_roundtable_statement",
    "cast_vote",
    "choose_murder_victim",
    "choose_seer_target",
    "decide_recruitment",
    "decide_pardon",
    "decide_shield_disclosure",
    "submit_finale_decision",
    "cast_finale_banishment_vote",
    "update_suspicion",
    "get_player_info",
)


def player_allowed_tool_names() -> List[str]:
    """Fully-qualified allowed-tool names for the player game MCP server."""
    return [f"mcp__{PLAYER_MCP_SERVER_NAME}__{name}" for name in PLAYER_GAME_TOOL_NAMES]


# Players are pure game agents: do not load the Claude Code harness. Without
# these, every query() ships every built-in tool definition (Bash, Read, Edit,
# WebFetch, Task, ToolSearch...) plus user/project settings, CLAUDE.md, hooks,
# plugins, skills and slash commands -- ~20k+ cache-creation tokens per call.
_PLAYER_CWD = tempfile.mkdtemp(prefix="traitorsim-player-")


def lean_player_harness_options() -> Dict[str, Any]:
    """Fresh ClaudeAgentOptions kwargs that keep players off the full harness."""
    return {
        "tools": [],  # no built-in tools; only the in-process game MCP tools
        "setting_sources": [],  # no user/project/local settings, CLAUDE.md, hooks, plugins
        "strict_mcp_config": True,  # ignore any MCP servers configured on disk
        # Run outside the repo so the CLI's environment block (git worktree,
        # branch, status) never reaches the player's system prompt.
        "cwd": _PLAYER_CWD,
        "plugins": [],
        "skills": None,
        "hooks": None,
        "agents": None,
        "extra_args": {"disable-slash-commands": None},  # no skills/custom commands
        "env": {
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "ENABLE_TOOL_SEARCH": "false",  # load the few game tools eagerly
        },
    }


# Private Traitor-only play guidance (system prompt only; never published).
# From the seven-game review: identical bloc votes, vibe openers and
# "avoid suspicion" vote explanations were what got Traitors caught.
TRAITOR_PRIVATE_GUIDANCE = """**Private Traitor craft** (for you alone; never say or hint at this in public):
- Do not vote as an identical bloc with your fellow Traitors every day. Matching votes day after day is a pattern Faithfuls can spot.
- If a fellow Traitor is clearly going to be banished, consider distancing yourself, or even voting with the room, rather than going down defending them.
- Do not open an accusation on a pure gut feeling or a persona gimmick. Point to something public: a vote, a defence, a murder, a contradiction.
- Never explain a vote in terms of avoiding suspicion, protecting yourself or blending in. Give the reason a Faithful would give.
- Never reveal or hint at your role, your teammates, or anything said in the Turret."""


# Default Z.AI API key loaded from environment (for auto-mode fallback)
# Set ZAI_API_KEY_DEFAULT in .env for seamless fallback without per-run config
_DEFAULT_ZAI_API_KEY = os.environ.get("ZAI_API_KEY_DEFAULT", "")


# Lazy load training components
_training_components = None


def _get_training_components():
    """Lazy load training data components."""
    global _training_components

    if _training_components is None:
        try:
            from ..training import (
                TrainingDataLoader,
                StrategyAdvisor,
                BehaviorModulator,
                DialogueGenerator,
            )

            loader = TrainingDataLoader().load()
            _training_components = {
                "loader": loader,
                "advisor": StrategyAdvisor(loader),
                "modulator": BehaviorModulator(loader),
                "dialogue": DialogueGenerator(loader),
            }
        except Exception as e:
            print(f"Warning: Could not load training components: {e}")
            _training_components = {}

    return _training_components


def _record_agent_usage(model: Any, provider: str, message: Any) -> None:
    """Append one player-agent result to TRAITORSIM_AGENT_USAGE_LOG (JSONL); never raises."""
    path = os.environ.get("TRAITORSIM_AGENT_USAGE_LOG")
    if not path:
        return
    try:
        import time as _time

        row = {
            "ts": _time.time(),
            "model": model,
            "provider": provider,
            "cost_usd": getattr(message, "total_cost_usd", None),
            "duration_ms": getattr(message, "duration_ms", None),
            "is_error": getattr(message, "is_error", None),
            "usage": getattr(message, "usage", None),
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str) + "\n")
    except Exception:
        pass


@dataclass
class AgentDecision:
    """Result from an agent decision-making process."""

    action: str  # "vote", "murder", "reflect"
    target: Optional[str] = None  # Player ID for vote/murder
    reasoning: str = ""  # Agent's explanation
    raw_response: Optional[str] = None  # Full SDK response


class PlayerAgentSDK:
    """Claude SDK-powered player agent with MCP tools.

    Uses the Claude Agent SDK properly:
    - MCP tools via create_sdk_mcp_server()
    - query() function for stateless queries
    - Async methods for parallel execution
    - Tool-based decision making (no regex extraction)

    Model Provider Support:
        Supports multiple model providers via configuration:
        - "anthropic": Claude models via Anthropic API (default)
        - "zai": GLM-4.7 via Z.AI API (Claude-compatible drop-in)
        - "auto": Try Anthropic first, fallback to Z.AI on failure

        Set via GameConfig.agent_model_provider or environment variable
        TRAITORSIM_AGENT_PROVIDER.
    """

    def __init__(
        self,
        player: Player,
        game_state: GameState,
        memory_manager: Optional[MemoryManager] = None,
        voice_emitter: Optional["VoiceEmitter"] = None,
        config: Optional[GameConfig] = None,
    ):
        """Initialize player agent with Claude SDK.

        Args:
            player: Player instance this agent controls
            game_state: Current game state (shared reference)
            memory_manager: File-based memory system
            voice_emitter: Optional VoiceEmitter for confessional voice synthesis
            config: Game configuration with model provider settings
        """
        self.player = player
        self.game_state = game_state
        self.memory_manager = memory_manager
        self.voice_emitter = voice_emitter
        self.config = config or GameConfig()

        # Resolve model provider from config or environment
        self._model_provider = self._resolve_model_provider()
        self._current_provider = (
            self._model_provider
        )  # Track active provider for fallback

        # Create tool context (shared with MCP tools via closure)
        self.tool_context = {
            "player_id": player.id,
            "player": player,
            "game_state": game_state,
            "memory_manager": memory_manager,
        }

        # Create MCP server config for this player
        # Note: We'll recreate this for each query to get fresh context
        self.mcp_server = None

    def _role_model(self) -> str:
        """Anthropic player model; TRAITORSIM_TRAITOR_MODEL overrides it for current Traitors.

        Checked per call, so a recruited Faithful switches on recruitment.
        Used for model-effect experiments (e.g. Sonnet Traitors, Haiku Faithfuls).
        """
        override = os.environ.get("TRAITORSIM_TRAITOR_MODEL")
        role = getattr(getattr(self.player, "role", None), "value", None)
        if override and role == "traitor":
            return override
        return self.config.agent_model

    def _resolve_model_provider(self) -> str:
        """Resolve the model provider from config or environment.

        Priority:
        1. TRAITORSIM_AGENT_PROVIDER environment variable
        2. GameConfig.agent_model_provider
        3. Default to "anthropic"

        Returns:
            Model provider string: "anthropic", "zai", or "auto"
        """
        env_provider = os.environ.get("TRAITORSIM_AGENT_PROVIDER", "").lower()
        if env_provider in ("anthropic", "zai", "auto"):
            return env_provider
        return self.config.agent_model_provider

    @contextmanager
    def _model_provider_context(self, provider: str):
        """Context manager to configure environment for a specific model provider.

        For Anthropic: Uses CLAUDE_CODE_OAUTH_TOKEN (no changes needed - SDK default)
        For Z.AI: Sets ANTHROPIC_BASE_URL and ANTHROPIC_API_KEY with Z.AI credentials

        Args:
            provider: Model provider ("anthropic" or "zai")

        Yields:
            The model name to use with this provider
        """
        provider_config = MODEL_PROVIDER_CONFIG.get(
            provider, MODEL_PROVIDER_CONFIG["anthropic"]
        )

        # Save original environment (only for Z.AI overrides)
        original_base_url = os.environ.get("ANTHROPIC_BASE_URL")
        original_api_key = os.environ.get("ANTHROPIC_API_KEY")

        try:
            if provider == "zai":
                # Z.AI requires ANTHROPIC_BASE_URL and ANTHROPIC_API_KEY
                # (it's a Claude-compatible API endpoint)
                base_url = self.config.zai_base_url or provider_config["base_url"]
                os.environ["ANTHROPIC_BASE_URL"] = base_url

                # Get Z.AI API key from config, environment, or default (for auto-mode fallback)
                api_key = (
                    self.config.zai_api_key
                    or os.environ.get("ZAI_API_KEY")
                    or _DEFAULT_ZAI_API_KEY  # Fallback to default for auto mode
                )
                os.environ["ANTHROPIC_API_KEY"] = api_key

                # Map model name for Z.AI
                model = self.config.agent_model
                model = provider_config["model_map"].get(model, "GLM-4.7")
                yield model

            else:  # anthropic (default)
                # Anthropic uses CLAUDE_CODE_OAUTH_TOKEN automatically
                # Just ensure we're not using Z.AI's base URL
                if "ANTHROPIC_BASE_URL" in os.environ:
                    del os.environ["ANTHROPIC_BASE_URL"]
                # Don't touch ANTHROPIC_API_KEY - SDK uses CLAUDE_CODE_OAUTH_TOKEN

                yield self._role_model()

        finally:
            # Restore original environment
            if original_base_url is not None:
                os.environ["ANTHROPIC_BASE_URL"] = original_base_url
            elif "ANTHROPIC_BASE_URL" in os.environ:
                del os.environ["ANTHROPIC_BASE_URL"]

            if original_api_key is not None:
                os.environ["ANTHROPIC_API_KEY"] = original_api_key
            elif provider == "zai" and "ANTHROPIC_API_KEY" in os.environ:
                # Only clean up if we set it for Z.AI
                del os.environ["ANTHROPIC_API_KEY"]

    def _get_system_prompt(self) -> str:
        """Generate system prompt with role, personality, and persona backstory.

        Returns:
            System prompt string with integrated persona context
        """
        mechanics = mechanics_for_config(self.config)
        role_value = self.player.role.value
        role_line = role_goal_text(role_value, mechanics)
        traitor_guidance = (
            f"\n{TRAITOR_PRIVATE_GUIDANCE}\n" if role_value == "traitor" else ""
        )

        personality_desc = "\n".join(
            [
                f"- **{trait.title()}**: {value:.2f} (0.0=low, 1.0=high)"
                for trait, value in self.player.personality.items()
            ]
        )

        stats_desc = "\n".join(
            [
                f"- **{stat.replace('_', ' ').title()}**: {value:.2f}"
                for stat, value in self.player.stats.items()
            ]
        )

        private_knowledge = self.game_state.private_knowledge_for(self.player.id)
        teammate_context = ""
        teammates = private_knowledge.get("living_traitor_teammates")
        if teammates is not None:
            teammate_lines = "\n".join(
                f"- {teammate['name']} ({teammate['id']})" for teammate in teammates
            )
            if not teammate_lines:
                teammate_lines = "- None; you are the only living Traitor."
            teammate_context = (
                "\n**Living Traitor Teammates** (private knowledge):\n"
                f"{teammate_lines}\n"
            )

        # Build persona context section
        persona_context = ""
        if self.player.backstory:
            persona_context = f"""
**Your Background**:
{self.player.backstory}

**Your Demographics**:
- Age: {self.player.demographics.get('age', 'Unknown')}
- From: {self.player.demographics.get('location', 'UK')}
- Occupation: {self.player.demographics.get('occupation', 'Unknown')}

**What Motivates You**:
{self.player.strategic_profile or 'Win the prize money'}

**How This Affects Your Gameplay**:
- Your {self.player.archetype_name or 'personality'} means you tend toward: {self._get_archetype_gameplay_hint()}
- Your background in {self.player.demographics.get('occupation', 'your field')} gives you {self._get_occupational_advantage()}
- Use language and references appropriate to {self.player.demographics.get('location', 'UK')} when speaking
"""

        # Role-safe season briefing: public rules + lore only, built from the
        # ruleset and shipped lore, never from game state (see world.bible).
        overlay = overlay_for_config(self.config)
        world_brief = player_world_brief_for_config(self.config)

        return f"""You are **{self.player.name}**, a contestant on "{overlay['show_title']}" filmed at {location_phrase(overlay)}.

**Your Role**: {role_line}
{teammate_context}{traitor_guidance}
{persona_context}
**Season Briefing** (public knowledge every contestant has):
{world_brief}
**Your Personality** (Big Five traits):
{personality_desc}

**Your Stats**:
{stats_desc}

**Important**:
- Use the MCP tools provided to make decisions
- Always call tools - do NOT just state your decision in text
- Roleplay your character authentically based on your background and personality
- Your personality AND life experiences should influence your reasoning and strategy
- High neuroticism = more paranoid; high agreeableness = less confrontational
- High extraversion = more vocal accusations; high openness = consider new theories
- Your role is secret: never state or hint at it, or at any private knowledge, in public
- {PUBLIC_SPEECH_RULES}

**Remember**: You must use tools to take actions. Stating "I vote for X" without calling cast_vote will NOT register your vote."""

    async def _emit_confessional(
        self,
        text: str,
        action: str,
        target: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Emit a confessional voice event (private player thoughts).

        Args:
            text: The player's private reasoning/thoughts
            action: What action this confessional is about (vote, murder, reflection)
            target: Target player ID if applicable
            metadata: Additional context
        """
        if not self.voice_emitter or not text:
            return

        try:
            from ..voice.voice_emitter import VoiceEvent, VoiceEventType, EmotionHint

            # Determine emotion based on role and action
            if self.player.role.value == "traitor":
                emotion = EmotionHint.CONSPIRATORIAL
            elif action == "vote":
                emotion = EmotionHint.SUSPICIOUS
            else:
                emotion = EmotionHint.NEUTRAL

            event = VoiceEvent(
                event_type=VoiceEventType.CONFESSIONAL,
                text=text,
                speaker_id=self.player.id,
                speaker_name=self.player.name,
                emotion=emotion,
                day=self.game_state.day,
                phase="confessional",
                priority=4,  # Medium priority
                metadata={
                    "action": action,
                    "target": target,
                    "role": self.player.role.value,
                    "archetype": self.player.archetype_name,
                    **(metadata or {}),
                },
            )

            await self.voice_emitter.emit(event)

        except Exception as e:
            # Voice emission should never break agent logic
            print(f"Warning: Failed to emit confessional voice: {e}")

    def _get_archetype_gameplay_hint(self) -> str:
        """Get gameplay hint from archetype definition."""
        if not self.player.archetype_id:
            return "strategic and observant play"

        from ..core.archetypes import get_archetype

        archetype = get_archetype(self.player.archetype_id)

        if archetype:
            return archetype.gameplay_tendency
        else:
            return "strategic and observant play"

    def _get_occupational_advantage(self) -> str:
        """Derive gameplay advantage from occupation."""
        occupation = self.player.demographics.get("occupation", "").lower()

        # Map common occupations to advantages
        if any(x in occupation for x in ["nurse", "doctor", "therapist", "counselor"]):
            return "strong people-reading skills and empathy"
        elif any(x in occupation for x in ["teacher", "professor", "lecturer"]):
            return "ability to read group dynamics and influence opinions"
        elif any(
            x in occupation for x in ["engineer", "analyst", "programmer", "scientist"]
        ):
            return "logical pattern recognition and systematic analysis"
        elif any(x in occupation for x in ["police", "detective", "investigator"]):
            return "interrogation instincts (though possibly overconfident)"
        elif any(x in occupation for x in ["lawyer", "barrister", "solicitor"]):
            return "argumentative skills and logical persuasion"
        elif any(x in occupation for x in ["actor", "performer", "entertainer"]):
            return "deception detection and performance skills"
        elif any(x in occupation for x in ["sales", "marketing", "business"]):
            return "persuasion and reading buying signals"
        elif any(x in occupation for x in ["military", "soldier", "officer"]):
            return "strategic thinking and discipline (but may be rigid)"
        else:
            return "a unique perspective on human behavior"

    def _get_phase_guidance(self, phase: str) -> str:
        """Get phase-specific behavioral guidance from training data.

        Args:
            phase: Current game phase (breakfast, mission, social, roundtable, turret)

        Returns:
            Phase-specific guidance string
        """
        components = _get_training_components()
        if not components or "modulator" not in components:
            return ""

        try:
            from ..training.training_data_loader import OCEANTraits

            ocean = OCEANTraits.from_dict(self.player.personality)

            modulator = components["modulator"]
            guidance = modulator.get_phase_guidance(
                phase=phase,
                role=self.player.role.value,
                personality=ocean,
                game_context={
                    "day": self.game_state.day,
                    "alive_count": len(list(self.game_state.alive_players)),
                },
            )

            if guidance:
                return (
                    f"\n**Phase Guidance for {phase.title()}**:\n{guidance.personality_summary}\n\nExpected behaviors:\n"
                    + "\n".join(f"- {b}" for b in guidance.expected_behaviors[:3])
                    + "\n\nAvoid:\n"
                    + "\n".join(f"- {b}" for b in guidance.avoid_behaviors[:3])
                )
        except Exception:
            pass  # Silently fall back to no guidance

        return ""

    def _get_strategy_recommendation(self, phase: str) -> str:
        """Get strategy recommendation for the current context.

        Args:
            phase: Current game phase

        Returns:
            Strategy recommendation string
        """
        components = _get_training_components()
        if not components or "advisor" not in components:
            return ""

        try:
            from ..training.training_data_loader import OCEANTraits

            ocean = OCEANTraits.from_dict(self.player.personality)

            advisor = components["advisor"]
            recommendations = advisor.get_recommendations(
                role=self.player.role.value,
                phase=phase,
                personality=ocean,
                game_context={
                    "day": self.game_state.day,
                    "alive_count": len(list(self.game_state.alive_players)),
                },
                top_k=2,
            )

            if recommendations:
                rec = recommendations[0]
                return f"\n**Recommended Strategy**: {rec.strategy.name}\n{rec.strategy.description[:150]}...\n\n{rec.example_application}"
        except Exception:
            pass

        return ""

    def _build_options(
        self, model: Optional[str] = None, thinking: Optional[Dict[str, Any]] = None
    ) -> ClaudeAgentOptions:
        """Build Claude Agent options with MCP server.

        Creates a fresh MCP server with the current tool context.

        Args:
            model: Model name to use (defaults to config.agent_model)

        Returns:
            ClaudeAgentOptions configured for this agent
        """
        # Import here to avoid circular import
        from ..mcp.sdk_tools import create_game_tools_for_player, create_sdk_mcp_server

        # Create tools with shared context
        tools = create_game_tools_for_player(self.tool_context)

        # Create MCP server
        mcp_server = create_sdk_mcp_server(
            name=f"traitorsim_game_{self.player.id}",
            version="1.0.0",
            tools=tools,
        )

        # Use provided model or default from config
        model_name = model or self._role_model()

        return ClaudeAgentOptions(
            mcp_servers={PLAYER_MCP_SERVER_NAME: mcp_server},
            # The SDK exposes in-process MCP tools as mcp__<server>__<tool>.
            allowed_tools=player_allowed_tool_names(),
            system_prompt=self._get_system_prompt(),
            model=model_name,
            permission_mode="bypassPermissions",  # Auto-approve tool use (requires non-root)
            max_turns=10,  # Allow tool loops
            **lean_player_harness_options(),
            **({"thinking": thinking} if thinking else {}),
        )

    async def _query_with_fallback(
        self, prompt: str, thinking: Optional[Dict[str, Any]] = None
    ) -> Optional[ResultMessage]:
        """Execute a query with automatic fallback to alternate provider.

        Tries the primary provider first. If it fails and fallback is enabled,
        retries with the fallback provider.

        Args:
            prompt: The prompt to send to the model

        Returns:
            The ResultMessage from successful query, or None if all attempts failed
        """
        providers_to_try = []

        if self._model_provider == "auto":
            # Auto mode: try anthropic first, then zai
            providers_to_try = ["anthropic", "zai"]
        elif self._model_provider == "anthropic" and self.config.agent_fallback_enabled:
            # Anthropic with fallback enabled
            providers_to_try = ["anthropic", "zai"]
        elif self._model_provider == "zai" and self.config.agent_fallback_enabled:
            # Z.AI with fallback enabled (fallback to anthropic)
            providers_to_try = ["zai", "anthropic"]
        else:
            # Single provider, no fallback
            providers_to_try = [self._model_provider]

        last_error = None

        for provider in providers_to_try:
            try:
                with self._model_provider_context(provider) as model:
                    self._current_provider = provider
                    options = self._build_options(model=model, thinking=thinking)
                    self._last_thinking = []

                    async for message in query(prompt=prompt, options=options):
                        if isinstance(message, AssistantMessage):
                            for block in message.content:
                                if isinstance(block, ThinkingBlock) and block.thinking:
                                    self._last_thinking.append(block.thinking)
                        if isinstance(message, ResultMessage):
                            _record_agent_usage(model, provider, message)
                            return message

                    # If we get here without a ResultMessage, query completed
                    return None

            except Exception as e:
                last_error = e
                provider_name = (
                    "Z.AI GLM-4.7" if provider == "zai" else "Anthropic Claude"
                )
                print(f"Warning: {provider_name} failed for {self.player.name}: {e}")

                if provider != providers_to_try[-1]:
                    next_provider = providers_to_try[
                        providers_to_try.index(provider) + 1
                    ]
                    next_name = (
                        "Z.AI GLM-4.7" if next_provider == "zai" else "Anthropic Claude"
                    )
                    print(f"  Falling back to {next_name}...")
                continue

        # All providers failed
        if last_error:
            raise last_error
        return None

    async def choose_seer_target_async(
        self, directive_id: str, holder_id: str, allowed_target_ids: List[str]
    ) -> Optional[str]:
        """Submit one bounded private Seer target and erase all tool context."""
        active = {
            "directive_id": directive_id,
            "day": self.game_state.day,
            "holder_id": holder_id,
            "allowed_target_ids": list(allowed_target_ids),
        }
        self.tool_context["active_seer_directive"] = active
        self.tool_context.pop("seer_target_result", None)
        self.tool_context.pop("seer_action_invalid", None)
        prompt = (
            "Use the private `choose_seer_target` tool exactly once. "
            f"Directive: {directive_id}. Holder: {holder_id}. "
            f"Exact eligible IDs: {json.dumps(allowed_target_ids)}. "
            "Choose using only your existing contestant-safe knowledge."
        )
        try:
            await self._query_with_fallback(prompt)
            result = self.tool_context.get("seer_target_result")
            if not isinstance(result, dict):
                return None
            if (
                result.get("directive_id") != directive_id
                or result.get("holder_id") != holder_id
                or result.get("target_player_id") not in allowed_target_ids
            ):
                return None
            return result["target_player_id"]
        except Exception:
            return None
        finally:
            self.tool_context.pop("active_seer_directive", None)
            self.tool_context.pop("seer_target_result", None)
            self.tool_context.pop("seer_action_invalid", None)

    async def decide_recruitment_async(
        self, mode: str, directive_id: str, night: int
    ) -> Optional[Dict[str, Any]]:
        """Privately answer one offer and always erase ephemeral context.

        This result is advisory. The engine independently validates it and is the
        only component allowed to apply role or elimination changes.
        """
        offer = {
            "directive_id": directive_id,
            "night": night,
            "mode": mode,
            "target_player_id": self.player.id,
        }
        self.tool_context["active_recruitment_offer"] = offer
        self.tool_context["recruitment_offer"] = dict(offer)
        self.tool_context.pop("recruitment_decision_result", None)
        brief = recruitment_offer_brief(mode, mechanics_for_config(self.config))
        prompt = (
            "Night "
            f"{night}: the Traitors have made you a private offer to join them.\n\n"
            f"{brief}\n\n"
            "Call `decide_recruitment` exactly once with directive_id "
            f"`{directive_id}`, mode `{mode}`, decision true to accept or false "
            "to refuse, and concise private reasoning. Do not use a public "
            "action for this decision."
        )
        fallback = {
            "directive_id": directive_id,
            "mode": mode,
            "decision": mode in ("sole_traitor_ultimatum", "duel", "accomplice_trial"),
            "reasoning": "Deterministic mode fallback applied.",
            "decision_status": "technical_fallback",
        }
        try:
            await self._query_with_fallback(prompt)
            result = self.tool_context.get("recruitment_decision_result")
            if not isinstance(result, dict):
                return fallback
            return {
                "directive_id": result.get("directive_id"),
                "mode": result.get("mode"),
                "decision": result.get("decision"),
                "reasoning": result.get("reasoning"),
            }
        except Exception:
            return fallback
        finally:
            self.tool_context.pop("active_recruitment_offer", None)
            self.tool_context.pop("recruitment_offer", None)
            self.tool_context.pop("recruitment_decision_result", None)

    async def decide_pardon_async(
        self, *, day: int, banished_player_id: str
    ) -> Optional[bool]:
        """Answer the engine's pardon offer through the single-use MCP tool.

        The engine places the offer in ``tool_context["active_pardon_offer"]``.
        Returns the submitted boolean, or None (the banishment stands) when no
        matching offer is active, the tool was not called, or a call was invalid.
        """
        offer = self.tool_context.get("active_pardon_offer")
        if offer != {"day": day, "banished_player_id": banished_player_id}:
            return None
        self.tool_context.pop("pardon_decision_result", None)
        self.tool_context.pop("pardon_action_invalid", None)
        banished = self.game_state.get_player(banished_player_id)
        name = banished.name if banished is not None else banished_player_id
        # No role-reveal hint: whether this banishment would reveal a role can
        # be host-only (New Blood's reveal stop), so the brief stays generic.
        brief = pardon_brief(name, mechanics_for_config(self.config))
        prompt = (
            f"Round Table, day {day}: the vote has fallen on {name} "
            f"(`{banished_player_id}`). You hold the pardon. It can be used once, "
            "only now.\n\n"
            f"{brief}\n\n"
            f"Call `decide_pardon` exactly once with day {day}, banished_player_id "
            f"`{banished_player_id}`, a boolean decision (true = pardon), and concise "
            "private reasoning based only on what you have seen."
        )
        self.last_pardon_reasoning = None
        try:
            await self._query_with_fallback(prompt)
            if self.tool_context.get("pardon_action_invalid"):
                return None
            result = self.tool_context.get("pardon_decision_result")
            if (
                not isinstance(result, dict)
                or result.get("day") != day
                or result.get("banished_player_id") != banished_player_id
                or not isinstance(result.get("decision"), bool)
            ):
                return None
            reasoning = result.get("reasoning")
            if isinstance(reasoning, str) and reasoning.strip():
                self.last_pardon_reasoning = reasoning.strip()[:500]
            return result["decision"]
        except Exception:
            return None
        finally:
            self.tool_context.pop("pardon_decision_result", None)
            self.tool_context.pop("pardon_action_invalid", None)

    async def decide_shield_disclosure_async(
        self, *, grant_id: str
    ) -> Optional[Dict[str, Any]]:
        """Ask the holder what to do with a secret Shield; None keeps it secret."""
        offer = self.tool_context.get("active_shield_offer")
        if offer != {"grant_id": grant_id}:
            return None
        self.tool_context.pop("shield_disclosure_result", None)
        self.tool_context.pop("shield_disclosure_invalid", None)
        others = ", ".join(
            f"{p.name} (`{p.id}`)"
            for p in self.game_state.alive_players
            if p.id != self.player.id
        )
        prompt = (
            "You won a Shield at today's mission and nobody else saw it go to you. "
            "It protects you from murder tonight only. Choose what to do with that "
            "information:\n"
            "- keep_secret: nobody learns you have it. If the Traitors pick you "
            "tonight and fail, people may later ask why you hid it.\n"
            "- tell: privately tell 1-3 players you trust. They will know, and if "
            "one of them is a Traitor, the Traitors know too.\n"
            "- announce: everyone knows. The Traitors will not waste a murder on "
            "you, but people may wonder why you wanted protection.\n"
            "On the show, players do all three; none is the safe default.\n\n"
            f"Living players: {others}\n\n"
            f"Call `decide_shield_disclosure` exactly once with grant_id `{grant_id}`, "
            "a mode, told_player_ids (only for tell), and short private reasoning."
        )
        try:
            await self._query_with_fallback(prompt)
            if self.tool_context.get("shield_disclosure_invalid"):
                return None
            result = self.tool_context.get("shield_disclosure_result")
            if not isinstance(result, dict) or result.get("grant_id") != grant_id:
                return None
            return dict(result)
        except Exception:
            return None
        finally:
            self.tool_context.pop("shield_disclosure_result", None)
            self.tool_context.pop("shield_disclosure_invalid", None)

    async def decide_finale_end_banish_async(
        self, finale_round: int, allowed_options: List[str]
    ) -> Optional[Dict[str, Any]]:
        """Submit one public finale decision through strict MCP authority."""
        prompt = (
            f"Final firepit round {finale_round}. Options are exactly {allowed_options}. "
            "Call `submit_finale_decision` exactly once with the current round, your "
            "decision, and a concise public explanation. Do not reveal role knowledge."
        )
        try:
            await self._query_with_fallback(prompt)
            result = self.tool_context.get("finale_action_result")
            return dict(result) if isinstance(result, dict) else None
        except Exception:
            return None

    async def cast_finale_banishment_vote_async(
        self,
        finale_round: int,
        subround: str,
        allowed_target_ids: List[str],
        public_rounds: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """Submit one private finale ballot whose explanation is later public."""
        prompt = (
            f"Final firepit round {finale_round}, {subround} ballot. Exact targets: "
            f"{json.dumps(allowed_target_ids)}. Published role-free rounds: "
            f"{json.dumps(public_rounds, ensure_ascii=True)}. Call "
            "`cast_finale_banishment_vote` exactly once with a concise public explanation."
        )
        try:
            await self._query_with_fallback(prompt)
            result = self.tool_context.get("finale_action_result")
            return dict(result) if isinstance(result, dict) else None
        except Exception:
            return None

    def _traitor_ballot_options(self) -> str:
        """Ballot options and their consequences for Traitors (opt-in experiment).

        Enabled by TRAITORSIM_TRAITOR_BALLOT_OPTIONS=1. Lays out each option with
        its downside; it does not recommend one.
        """
        mode = os.environ.get("TRAITORSIM_TRAITOR_BALLOT_OPTIONS")
        if mode not in ("1", "nudge"):
            return ""
        if getattr(getattr(self.player, "role", None), "value", None) != "traitor":
            return ""
        if mode == "1":
            return TRAITOR_BALLOT_OPTIONS + "\n"
        target = self._room_target_teammate()
        if not target:
            return ""
        return TRAITOR_ROOM_ON_TEAMMATE.format(name=target["name"]) + "\n"

    def _room_target_teammate(self) -> Optional[Dict[str, Any]]:
        """Living teammate the room is converging on, from public accusations.

        Converging = the most-accused player at this Round Table, accused by at
        least two distinct other speakers, and a living teammate of this Traitor.
        """
        try:
            knowledge = self.game_state.private_knowledge_for(self.player.id)
        except Exception:
            return None
        mates = {
            t["id"]: t for t in (knowledge.get("living_traitor_teammates") or [])
        }
        if not mates:
            return None
        accusers: Dict[str, set] = {}
        for st in self.tool_context.get("public_roundtable_transcript", []) or []:
            subj, spk = st.get("subject_id"), st.get("speaker_id")
            if st.get("stage") != "accusation" or not subj or spk in (None, subj):
                continue
            if spk == self.player.id:
                continue
            accusers.setdefault(subj, set()).add(spk)
        if not accusers:
            return None
        top = max(accusers.values(), key=len)
        leaders = [pid for pid, s in accusers.items() if len(s) == len(top)]
        if len(top) < 2 or len(leaders) != 1 or leaders[0] not in mates:
            return None
        return mates[leaders[0]]

    def _log_vote_thinking(self, vote_result: Optional[Dict[str, Any]]) -> None:
        """Append this vote's private model thinking to TRAITORSIM_VOTE_THINKING_LOG."""
        path = os.environ.get("TRAITORSIM_VOTE_THINKING_LOG")
        if not path:
            return
        try:
            row = {
                "day": getattr(self.game_state, "day", None),
                "player_id": self.player.id,
                "player_name": self.player.name,
                "role": getattr(self.player.role, "value", None),
                "target": (vote_result or {}).get("target"),
                "public_reasoning": (vote_result or {}).get("reasoning"),
                "thinking": list(getattr(self, "_last_thinking", []) or []),
            }
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            pass

    async def cast_vote_async(self) -> Optional[str]:
        """Make Round Table voting decision using MCP tools.

        Returns:
            Player ID of vote target, or None if failed
        """
        # Get training-data-driven guidance
        phase_guidance = self._get_phase_guidance("roundtable")
        # The advisor returns one fixed card per role here (every Traitor gets
        # "The Puppet Master", every Faithful "Alliance Building"), so it adds a
        # constant steer rather than personality-specific advice. Omitted at the ballot.
        strategy_rec = ""

        public_transcript = self.tool_context.get("public_roundtable_transcript", [])
        public_transcript_text = json.dumps(public_transcript, ensure_ascii=True)
        ballot_context = self.tool_context.get("active_ballot_round", {})
        round_id = ballot_context.get("round_id", "missing")
        allowed_ids = ballot_context.get("allowed_target_ids", [])
        public_ballot_rounds_text = json.dumps(
            self.tool_context.get("public_ballot_rounds", []), ensure_ascii=True
        )
        record_text = self.tool_context.get("public_record_summary") or (
            "Nothing has happened at a Round Table or breakfast yet."
        )
        prompt = f"""It's Round Table voting time. You must vote to banish someone.

**The public record so far (murders, banishments with any revealed role, and how everyone voted)**:
{record_text}

**Authoritative ballot round**: {round_id}
**Exact allowed target IDs**: {json.dumps(allowed_ids, ensure_ascii=True)}

**Authoritative published ballot rounds**:
{public_ballot_rounds_text}

**Authoritative public Round Table transcript**:
{public_transcript_text}

**Steps**:
1. Call `get_game_state` to see who's alive
2. Call `get_my_suspicions` to check your current suspicion scores
3. Call `cast_vote` with your target_player_id and reasoning
{phase_guidance}

Your reasoning is read aloud to everyone. {BALLOT_SPEECH_STYLE} {PUBLIC_SPEECH_RULES}
{BALLOT_INDEPENDENCE}
{self._traitor_ballot_options()}{strategy_rec}

Think strategically based on your role and personality. You MUST call the cast_vote tool."""

        try:
            # Clear previous results
            self.tool_context.pop("vote_result", None)

            # Query with automatic fallback support. Optional private thinking
            # (summarized) is captured for analysis only; never shown to players.
            thinking = None
            if os.environ.get("TRAITORSIM_VOTE_THINKING") == "1":
                thinking = {"type": "enabled", "budget_tokens": 2000, "display": "summarized"}
            if thinking:
                await self._query_with_fallback(prompt, thinking=thinking)
            else:
                await self._query_with_fallback(prompt)

            # Extract vote from shared context (cast_vote tool stored it)
            vote_result = self.tool_context.get("vote_result")
            if thinking:
                self._log_vote_thinking(vote_result)

            if vote_result:
                self._last_vote_advisory = dict(vote_result)
                target = vote_result["target"]
                reasoning = vote_result.get("reasoning", "No reasoning provided")

                # Emit confessional voice event with reasoning
                await self._emit_confessional(
                    text=reasoning,
                    action="vote",
                    target=target,
                )

                return target
            else:
                # Fallback: emergency random vote
                print(
                    f"Warning: {self.player.name} didn't call cast_vote tool, using fallback"
                )
                return self._emergency_fallback_vote()

        except Exception as e:
            print(f"Error in cast_vote_async for {self.player.name}: {e}")
            import traceback

            traceback.print_exc()
            return self._emergency_fallback_vote()
        finally:
            self.tool_context.pop("vote_result", None)
            self.tool_context.pop("active_ballot_round", None)
            self.tool_context.pop("ballot_action_invalid", None)

    async def make_public_roundtable_statement_async(
        self,
        stage: str,
        public_transcript: List[Dict[str, Any]],
        accusation_statement_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Make an accusation or defence through the structured public tool.

        The engine supplies the authoritative stage and role-free transcript.
        Ephemeral public-tool context is always removed before returning.
        """
        accusation_ids = list(accusation_statement_ids or [])
        record_text = self.tool_context.get("public_record_summary") or (
            "Nothing has happened at a Round Table or breakfast yet."
        )
        avoid = self.tool_context.get("phrases_to_avoid") or []
        avoid_text = (
            "\n**Phrases already overused today (do not repeat them; find your own words)**: "
            + "; ".join(f'"{phrase}"' for phrase in avoid)
            if avoid
            else ""
        )
        length = self.tool_context.get("statement_length")
        if length in TURN_BUDGETS:
            length_text = (
                f"This turn is {length}: {TURN_STYLE[length]}. "
                f"About {TURN_BUDGETS[length]} words at most."
            )
        else:
            length_text = "Keep the public text concise."
        tally = self.tool_context.get("accusation_tally")
        quiet = self.tool_context.get("quiet_players") or []
        moment_lines = []
        if tally and stage == "accusation":
            moment_lines.append(
                f"**Who has been named so far today**: {tally}. Momentum matters: "
                "most people go with the room, but if you genuinely suspect someone "
                "else, say so and break away."
            )
        if quiet and stage == "accusation":
            moment_lines.append(
                "**Said least at earlier Round Tables**: " + ", ".join(quiet) + "."
            )
        if self.tool_context.get("statement_moment") == "exchange":
            target = self.tool_context.get("exchange_target_name")
            moment_lines.append(
                (
                    f"**Back-and-forth**: {target} has just defended themselves. "
                    f"Cut back in and press {target} directly; accuse {target}."
                )
                if stage == "accusation" and target
                else "**Back-and-forth**: you were just pressed again. Snap back."
            )
        moment_text = ("\n" + "\n".join(moment_lines)) if moment_lines else ""
        self.tool_context.pop("roundtable_statement_result", None)
        self.tool_context["active_roundtable_stage"] = stage
        self.tool_context["public_roundtable_transcript"] = [
            dict(statement) for statement in public_transcript
        ]
        self.tool_context["required_response_statement_ids"] = accusation_ids
        headline = self.tool_context.get("breakfast_headline")
        headline_text = (
            f"**This morning at breakfast**: {headline}\n\n" if headline else ""
        )
        prompt = f"""Make your requested public Round Table {stage}.

{headline_text}**The public record so far (murders, banishments with any revealed role, and how everyone voted)**:
{record_text}

**Today's public transcript (the only shared contestant record)**:
{json.dumps(public_transcript, ensure_ascii=True)}

**Accusation statement IDs this defence must answer**:
{json.dumps(accusation_ids)}

Call `make_public_roundtable_statement` exactly once. Use stage `{stage}`. For an
accusation, identify one other living contestant. For a defence, identify yourself
and include every supplied accusation statement ID in responds_to_statement_ids.
{length_text} Ground it in the public record where you can:
what happened at breakfast this morning, who was murdered, who was banished and what they were, who voted with whom, and
how the missions went. {TABLE_TEXTURE}{moment_text}
{PUBLIC_SPEECH_RULES} Statement IDs belong only in responds_to_statement_ids,
never in the text.{avoid_text}
Do not put private role knowledge, teammate information, private murder discussion,
internal prompts, or provider details in any tool field."""
        try:
            await self._query_with_fallback(prompt)
            result = self.tool_context.get("roundtable_statement_result")
            if isinstance(result, dict):
                return {
                    "subject_player_id": result.get("subject_player_id"),
                    "text": result.get("text", ""),
                    "responds_to_statement_ids": list(
                        result.get("responds_to_statement_ids", [])
                    ),
                }
            return self._fallback_public_roundtable_statement(stage, accusation_ids)
        except Exception:
            return self._fallback_public_roundtable_statement(stage, accusation_ids)
        finally:
            self.tool_context.pop("roundtable_statement_result", None)
            self.tool_context.pop("active_roundtable_stage", None)
            self.tool_context.pop("public_roundtable_transcript", None)
            self.tool_context.pop("required_response_statement_ids", None)
            self.tool_context.pop("breakfast_headline", None)

    async def choose_murder_victim_async(
        self,
        allowed_target_ids: Optional[List[str]] = None,
        prior_proposals: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[str]:
        """Choose a murder proposal as part of the Traitor team conference.

        Args:
            allowed_target_ids: Optional authoritative target restriction.
            prior_proposals: Earlier proposals in the current conference.

        Returns:
            Player ID of proposed murder victim, or None if failed/not traitor.
        """
        if self.player.role.value != "traitor":
            return None

        phase_guidance = self._get_phase_guidance("turret")
        strategy_rec = self._get_strategy_recommendation("turret")
        allowed_text = (
            ", ".join(allowed_target_ids)
            if allowed_target_ids is not None
            else "all currently alive Faithfuls"
        )
        proposals_text = prior_proposals or []
        # The director recruitment policy reuses this conclave tool to let the
        # Traitors nominate tonight's recruitment target (host-set, private).
        recruiting = self.tool_context.get("conclave_purpose") == "recruitment"
        task = (
            "Nominate one Faithful the Traitors should try to RECRUIT tonight "
            "(no murder is chosen here; record your nominee with the "
            "choose_murder_victim tool)"
            if recruiting
            else "Propose a Faithful to murder tonight"
        )

        known_shields = turret_known_shield_holders(self.game_state, self.player.id)
        if known_shields:
            shield_text = "; ".join(
                f"{item['name']} ({item['id']}) - "
                + ("announced publicly" if item["public"] else "told to your team privately")
                for item in known_shields
            )
            shield_text += (
                ". A shielded player cannot be murdered tonight; picking one wastes "
                "the murder, and an attempt on a secret Shield tells everyone at "
                "breakfast that someone was protected."
            )
        else:
            shield_text = (
                "none known to your team. Someone may still hold a secret one."
            )
        prompt = f"""It's the Turret phase. {task} as part of the Traitor team conference.

**Authoritative eligible target IDs**: {allowed_text}
**Earlier team proposals**: {proposals_text}
**Shields your team knows about tonight**: {shield_text}

**Steps**:
1. Call `get_game_state` to see who's alive
2. Call `get_my_suspicions` to see who suspects you
3. Call `choose_murder_victim` with an eligible victim_player_id and strategic reasoning
{phase_guidance}
{strategy_rec}

Consider: Who is the biggest threat? Who suspects you? What creates chaos?
You MUST call the choose_murder_victim tool."""

        try:
            self.tool_context.pop("murder_choice", None)
            self.tool_context["allowed_murder_target_ids"] = (
                None if allowed_target_ids is None else set(allowed_target_ids)
            )
            self.tool_context["prior_murder_proposals"] = list(prior_proposals or [])
            self.last_murder_reasoning = ""

            await self._query_with_fallback(prompt)
            murder_choice = self.tool_context.get("murder_choice")

            if murder_choice:
                victim = murder_choice["victim"]
                reasoning = murder_choice.get("reasoning", "Strategic elimination")
                self.last_murder_reasoning = reasoning
                await self._emit_confessional(
                    text=reasoning,
                    action="recruitment_nomination" if recruiting else "murder",
                    target=victim,
                )
                return victim

            print(f"Warning: {self.player.name} didn't call choose_murder_victim tool")
            return None

        except Exception as e:
            print(f"Error in choose_murder_victim_async for {self.player.name}: {e}")
            import traceback

            traceback.print_exc()
            return None
        finally:
            self.tool_context.pop("allowed_murder_target_ids", None)
            self.tool_context.pop("prior_murder_proposals", None)

    async def reflect_on_day_async(self, events: List[str]) -> None:
        """Reflect on day's events and update suspicions.

        Args:
            events: List of event descriptions from the day
        """
        events_text = "\n".join([f"- {event}" for event in events])

        # Get training-data-driven guidance for social reflection
        phase_guidance = self._get_phase_guidance("social")

        prompt = f"""Reflect on today's events and update your suspicions.

**Events**:
{events_text}

**Steps**:
1. Call `get_game_state` to see current situation
2. Call `get_my_suspicions` to see your current scores
3. Analyze events based on your personality
4. Call `update_suspicion` for any players whose suspicion changed
{phase_guidance}

**Key Observation Patterns** (from real Traitors games):
- **Voting Clusters**: Do certain players always vote together?
- **Defense Patterns**: Who rushes to defend whom?
- **Survival Patterns**: Who never gets murdered? (Traitors protect Traitors)
- **Breakfast Tells**: Who enters last but survives night after night?
- **Mission Sabotage**: Unexplained failures may indicate Traitors

Think about:
- Who defended whom?
- Who voted with/against the group?
- If there was a murder, why wasn't X killed? (Are they a traitor?)
- Mission performance patterns

Update suspicions as needed using the update_suspicion tool."""

        try:
            # Query with automatic fallback support
            await self._query_with_fallback(prompt)

            # Reflection complete (updates written to trust matrix via tools)

        except Exception as e:
            print(f"Error in reflect_on_day_async for {self.player.name}: {e}")

    def _emergency_fallback_vote(self) -> Optional[str]:
        """Emergency fallback: Random valid vote target.

        Returns:
            Random alive player ID (not self)
        """
        import random

        valid_targets = [
            p.id for p in self.game_state.alive_players if p.id != self.player.id
        ]
        return random.choice(valid_targets) if valid_targets else None

    def _fallback_public_roundtable_statement(
        self, stage: str, accusation_statement_ids: List[str]
    ) -> Dict[str, Any]:
        """Return deterministic, role-neutral public words after model/tool failure."""
        if stage == "defence":
            return {
                "subject_player_id": self.player.id,
                "text": "I have heard the concerns and stand by my account of events.",
                "responds_to_statement_ids": list(accusation_statement_ids),
            }
        candidates = [
            player
            for player in self.game_state.alive_players
            if player.id != self.player.id
        ]
        if not candidates:
            return {
                "subject_player_id": self.player.id,
                "text": "I have no accusation to make from the available observations.",
                "responds_to_statement_ids": [],
            }
        subject = min(
            candidates,
            key=lambda candidate: (
                -(
                    self.game_state.trust_matrix.get_suspicion(
                        self.player.id, candidate.id
                    )
                    if self.game_state.trust_matrix is not None
                    else 0.5
                ),
                candidate.id,
            ),
        )
        return {
            "subject_player_id": subject.id,
            "text": (
                f"I am concerned about {subject.name} based on my observations so far."
            ),
            "responds_to_statement_ids": [],
        }

"""Async game engine for TraitorSim using dual-SDK architecture.

This engine orchestrates the complete game loop using:
- Claude Agent SDK for player agents (with MCP tools)
- Gemini Interactions API for Game Master (with server-side state)
- Async/parallel execution for performance
"""

import asyncio
import copy
import hashlib
import json
import math
import os
import random
from typing import Any, List, Dict, Mapping, Optional, Set, Tuple
from collections import Counter

from ..agents import player_backend as player_backend_mod
from ..agents.player_backend import PlayerBackend, create_player_backend
from ..agents.game_master_interactions import GameMasterInteractions
from ..core.game_state import (
    FinaleActionAuthority,
    FinaleActionKind,
    FinaleActionSubround,
    FinaleState,
    FinaleStatus,
    GameState,
    NoMurderFinalTransition,
    Player,
    RecruitmentDirective,
    PAIR_RECRUITMENT_MODES,
    RecruitmentMode,
    recruitment_directive_id,
    RecruitmentStatus,
    Role,
    SeerDirective,
    SeerDirectiveStatus,
    SeerHistoryRecord,
    ShieldGrantRequest,
    ShieldGrantStatus,
    ShieldVisibility,
    apply_shield_disclosure,
)
from ..core.config import GameConfig
from ..core.enums import GamePhase
from ..mcp.game_tools import PUBLIC_INTERNALS_REJECTED, PUBLIC_LENGTH_REJECTED
from ..core.deliberation import (
    find_tool_internals,
    phrases_to_avoid,
    breakfast_headline,
    public_record_summary,
    sanitise_public_text,
    speaking_order,
    TURN_BUDGETS,
    accusation_tally,
    exchange_pairs,
    quiet_players,
    turn_length,
)
from ..core.rulesets import ActiveRuleset, RulesetError, resolve_ruleset
from ..world.bible import gm_world_kwargs, load_overlay
from ..world.casting import cast_for_game
from ..core.phase_graph import (
    CursorStatus,
    PhaseGraphError,
    PhaseNode,
    advance_cursor,
    cursor_from_mapping,
    initial_cursor,
)
from ..core.terminal_policies import (
    LayoutId,
    RoleRevealMode,
    TerminalFamily,
    TerminalPolicyError,
    TerminalPolicyPack,
    TerminalTieKind,
    TerminalTiePolicy,
    TerminalTieResolutionKind,
    VoteOrEndChoice,
    get_admitted_terminal_policy_pack,
    resolve_terminal_tie_deadlock,
    resolve_vote_or_end,
)
from ..events import EventBus, EventType
from ..events.projection import build_projection_from_state
from ..events.replay import (
    PUBLIC_STATEMENT_TEXT_MAX_LENGTH,
    capture_knowledge_snapshot,
    is_valid_public_statement_text,
)
from ..director_contract.producer import (
    capture_event,
    capture_failed,
)
from ..memory.memory_manager import MemoryManager
from ..missions import MISSION_TYPES, MISSION_NAMES
from ..utils.logger import setup_logger
from ..voice import create_voice_emitter, VoiceMode


class GameEngineAsync:
    """Async game engine orchestrating player agents and game master.

    Uses dual-SDK architecture:
    - PlayerAgentSDK (Claude) for autonomous strategic decisions
    - GameMasterInteractions (Gemini) for dramatic narratives
    """

    def __init__(
        self,
        config: Optional[GameConfig] = None,
        event_bus: Optional[EventBus] = None,
        director_recorder=None,
    ):
        """Initialize async game engine.

        Args:
            config: Game configuration (uses defaults if None)
            event_bus: Optional event sink for the projection API; when None
                and config.enable_event_log is set, one is created at game start
        """
        self.config = config or GameConfig()
        # One resolved, frozen ruleset per game, selected by the config
        # (default uk_s3). Resolved before any provider/agent initialization so
        # an unexecutable profile fails closed here.
        self.ruleset = self._resolve_config_ruleset(self.config)
        self.game_state = GameState()
        self.event_bus = event_bus
        self.director_recorder = director_recorder
        self.logger = setup_logger("game_engine")

        # Create voice emitter if enabled
        self.voice_emitter = create_voice_emitter(
            mode=(
                VoiceMode(self.config.voice_mode)
                if self.config.voice_mode != "disabled"
                else VoiceMode.DISABLED
            )
        )
        if self.voice_emitter.is_enabled():
            self.logger.info(f"🎤 Voice mode: {self.config.voice_mode}")

        # Store voice emitter on game_state for access by other components
        self.game_state.voice_emitter = self.voice_emitter

        # Initialize Game Master
        self.gm = GameMasterInteractions(
            self.game_state,
            api_key=self.config.gemini_api_key or os.getenv("GEMINI_API_KEY"),
            model_name=self.config.gemini_model,
            voice_emitter=self.voice_emitter,
            **gm_world_kwargs(self.config, self.ruleset),
        )

        # Player agents (created after game state init)
        self.player_agents: Dict[str, PlayerBackend] = {}
        self._latest_vote_explanations: Dict[str, str] = {}
        self._pending_ballot_rounds: Dict[str, Dict[str, Any]] = {}
        self._published_ballot_round_ids: Set[str] = set()

        # Memory managers
        self.memory_managers: Dict[str, MemoryManager] = {}
        self._lifecycle_bootstrapped = False
        self._lifecycle_winner: Optional[Role] = None
        self._lifecycle_result: Optional[str] = None

    def _emit_event(
        self, event_type: EventType, payload: Optional[Dict] = None
    ) -> None:
        """Emit a typed event and refresh the world snapshot. Never raises:
        event logging must not be able to change game outcomes."""
        if not self.event_bus:
            capture_failed(self)
            return
        payload = dict(payload or {})
        if payload.get("role_revealed") is False:
            payload.pop("role", None)
        try:
            event = self.event_bus.emit(
                event_type,
                day=self.game_state.day,
                phase=self.game_state.phase,
                payload=payload,
                knowledge=capture_knowledge_snapshot(self.game_state),
            )
            capture_event(self, event)
            self.event_bus.write_snapshot(self._world_projection())
            self.event_bus.write_host_snapshot(self.game_state)
            self._write_host_audit()
        except Exception as e:
            capture_failed(self)
            self.logger.warning(f"Event log emission failed ({event_type}): {e}")

    def _write_host_audit(self) -> None:
        """Refresh the host-only ``host_audit.json``; never changes outcomes."""
        if not self.event_bus:
            return
        try:
            self.event_bus.write_host_audit(
                self.game_state, self._active_ruleset().identity
            )
        except Exception as exc:
            self.logger.warning(f"Host audit write failed: {exc}")

    @staticmethod
    def _resolve_config_ruleset(config: GameConfig) -> ActiveRuleset:
        """Resolve the config-selected ruleset; fail closed on any mismatch."""
        active = resolve_ruleset(
            config.ruleset_id,
            search_paths=tuple(getattr(config, "ruleset_search_paths", ()) or ()),
        )
        if config.ruleset_id is not None:
            roster = active.mechanics["roster"]
            if (config.total_players, config.num_traitors) != (
                roster["size"],
                roster["initial_traitors"],
            ):
                raise RulesetError(
                    f"config roster {config.total_players}/{config.num_traitors} "
                    f"does not match {active.ruleset_id} roster "
                    f"{roster['size']}/{roster['initial_traitors']}"
                )
        return active

    def _active_ruleset(self) -> ActiveRuleset:
        """The game's resolved ruleset (resolved lazily for ``__new__`` engines)."""
        active = getattr(self, "ruleset", None)
        if not isinstance(active, ActiveRuleset):
            config = getattr(self, "config", None)
            active = (
                self._resolve_config_ruleset(config)
                if config is not None
                else resolve_ruleset(None)
            )
            self.ruleset = active
        return active

    def _world_overlay(self):
        active = self._active_ruleset()
        cached = getattr(self, "_world_overlay_cache", None)
        if cached is None or cached[0] is not active:
            cached = (active, load_overlay(active))
            self._world_overlay_cache = cached
        return cached[1]

    def _world_projection(self):
        return build_projection_from_state(
            self.game_state,
            self.event_bus.session_id,
            ruleset=self._active_ruleset().world_projection_fields(),
            overlay=self._world_overlay(),
        )

    def _emit_session_started(self) -> None:
        """Shared bootstrap emission, after initial assignment/start announcement."""
        self._emit_event(
            EventType.SESSION_STARTED,
            {
                "players": [
                    {"id": p.id, "name": p.name} for p in self.game_state.players
                ],
                "total_players": self.config.total_players,
                "num_traitors": self.config.num_traitors,
                "rule_set": self.config.rule_set,
            },
        )

    def _initialize_players(self) -> None:
        """Initialize players and assign roles using persona library."""
        import random
        from ..persona.persona_loader import PersonaLoader

        # Reject unknown backends before roster mutation. Concordia stays opt-in;
        # claude_sdk remains the default and does not import Concordia.
        backend = player_backend_mod.ensure_supported_agent_backend(
            self.config.agent_backend
        )
        if backend == player_backend_mod.CONCORDIA_BACKEND:
            player_backend_mod.ensure_concordia_runtime()

        # Replace only roster-derived state while preserving this GameState instance
        # and its game history (the Game Master retains a reference to the state).
        # This is a superset of origin/main's idempotent roster reset.
        self._clear_seer_contexts()
        self._clear_recruitment_contexts()
        self._clear_roundtable_contexts()
        self._clear_finale_contexts()
        self.game_state.players = []
        self.game_state.trust_matrix = None
        self.game_state.seer_directives = []
        self.game_state.seer_history = []
        self.game_state.seer_private_knowledge = {}
        self.game_state.recruitment_directives = []
        self.game_state.recruitment_history = []
        self.game_state.last_traitor_banishment_day = None
        self.game_state.director_recruitment_policy_history = []
        self.game_state.director_policy_history = []
        self.game_state.shield_grants = []
        self.game_state.no_murder_final_transition = NoMurderFinalTransition()
        self.game_state.finale = FinaleState()
        self.game_state.publicly_revealed_role_ids = set()
        self.game_state.prize_adjustment_history = []
        self.game_state.pardon_record = None
        self.game_state.public_day_record = []
        self.game_state.unmet_recruit_ids = []
        self.game_state.secret_traitor_id = None
        self.game_state.secret_traitor_active = False
        self.game_state.secret_traitor_record = None
        self.game_state.clear_pending_murder_reveal()
        self.game_state.seer_holder = None
        self.game_state.shield_holder = None
        self.player_agents = {}
        self.memory_managers = {}

        # Load personas from library
        if self.config.personality_generation == "archetype":
            try:
                loader = PersonaLoader(self.config.persona_library_path)
                personas = cast_for_game(
                    loader,
                    self._active_ruleset(),
                    self._world_overlay(),
                    self.config.total_players,
                    log=self.logger,
                )
                self.logger.info(f"Loaded {len(personas)} personas from library")

                # Create players from persona cards
                for i, persona in enumerate(personas):
                    player = Player(
                        id=f"player_{i:02d}",
                        name=persona.get("name", f"Player{i+1}"),
                        role=Role.FAITHFUL,  # Default, will reassign
                        personality=persona.get(
                            "personality",
                            {
                                "openness": 0.5,
                                "conscientiousness": 0.5,
                                "extraversion": 0.5,
                                "agreeableness": 0.5,
                                "neuroticism": 0.5,
                            },
                        ),
                        stats=persona.get(
                            "stats",
                            {
                                "intellect": 0.5,
                                "dexterity": 0.5,
                                "social_influence": 0.5,
                            },
                        ),
                        archetype_id=persona.get("archetype"),
                        archetype_name=persona.get("archetype_name"),
                        demographics=persona.get("demographics", {}),
                        backstory=persona.get("backstory"),
                        strategic_profile=persona.get("strategic_approach"),
                    )
                    self.game_state.players.append(player)

            except (FileNotFoundError, ValueError) as e:
                self.logger.error(f"Failed to load persona library: {e}")
                self.logger.error("Falling back to random personality generation")
                self._initialize_random_players()
        else:
            self._initialize_random_players()

        # Assign traitor roles
        traitor_indices = random.sample(
            range(self.config.total_players), self.config.num_traitors
        )
        for idx in traitor_indices:
            self.game_state.players[idx].role = Role.TRAITOR

        # Deliberation seed: configured, or drawn without touching the global
        # RNG stream, and recorded so the game's speaking order is replayable.
        self.game_state.game_seed = (
            self.config.game_seed
            if getattr(self.config, "game_seed", None) is not None
            else random.SystemRandom().getrandbits(32)
        )

        # Initialize trust matrix
        from ..core.game_state import TrustMatrix

        player_ids = [p.id for p in self.game_state.players]
        self.game_state.trust_matrix = TrustMatrix(player_ids)

        # Create player agents
        for player in self.game_state.players:
            # Create memory manager
            memory_manager = MemoryManager(player, self.config)
            memory_manager.initialize()
            self.memory_managers[player.id] = memory_manager

            # Create agent with config for model provider settings
            agent = create_player_backend(
                player, self.game_state, memory_manager, config=self.config
            )
            self.player_agents[player.id] = agent

        self.logger.info(f"Initialized {len(self.game_state.players)} players")
        self.logger.info(
            f"Traitors: {[p.name for p in self.game_state.players if p.role == Role.TRAITOR]}"
        )

        # Log archetype distribution if using personas
        if self.config.personality_generation == "archetype":
            archetypes = [
                p.archetype_name for p in self.game_state.players if p.archetype_name
            ]
            if archetypes:
                self.logger.info(f"Archetypes in play: {set(archetypes)}")

    def _initialize_random_players(self) -> None:
        """Fallback: Initialize players with random personalities."""
        import random

        self.logger.warning("Using random personality generation (no persona library)")

        for i in range(self.config.total_players):
            player = Player(
                id=f"player_{i:02d}",
                name=f"Player{i+1}",
                role=Role.FAITHFUL,
                personality={
                    "openness": random.uniform(0.2, 0.8),
                    "conscientiousness": random.uniform(0.2, 0.8),
                    "extraversion": random.uniform(0.2, 0.8),
                    "agreeableness": random.uniform(0.2, 0.8),
                    "neuroticism": random.uniform(0.2, 0.8),
                },
                stats={
                    "intellect": random.uniform(0.3, 0.9),
                    "dexterity": random.uniform(0.3, 0.9),
                    "social_influence": random.uniform(0.3, 0.9),
                },
            )
            self.game_state.players.append(player)

    async def run_game_async(self) -> str:
        """Run complete game asynchronously via the phase-graph cursor.

        Returns:
            Winner (\"FAITHFUL\" or \"TRAITOR\") or \"UNRESOLVED\"
        """
        await self._bootstrap_lifecycle_async()
        return await self.run_lifecycle_steps_async(max_steps=None)

    async def run_lifecycle_steps_async(
        self, max_steps: Optional[int] = None
    ) -> str:
        """Execute up to ``max_steps`` committed phase-graph nodes.

        Stops after a successful boundary when the step budget is exhausted so
        tests can checkpoint the cursor and resume without replaying completed
        nodes. ``max_steps=None`` runs until a terminal cursor status.
        """
        if not self._lifecycle_bootstrapped:
            await self._bootstrap_lifecycle_async()

        if max_steps is not None and (
            type(max_steps) is not int or isinstance(max_steps, bool) or max_steps < 0
        ):
            raise ValueError("max_steps must be a non-negative integer or None")

        steps_run = 0
        while True:
            cursor = self._require_ready_or_terminal_cursor()
            if cursor.status in {
                CursorStatus.COMPLETED.value,
                CursorStatus.UNRESOLVED.value,
                CursorStatus.FAILED.value,
            }:
                return self._finalize_lifecycle_result(cursor)

            if max_steps is not None and steps_run >= max_steps:
                return "IN_PROGRESS"

            await self._execute_lifecycle_node_async(cursor)
            steps_run += 1

    async def _bootstrap_lifecycle_async(self) -> None:
        """Session start + initial cursor. Idempotent for resume.

        Fresh engines with a pre-installed non-initial authoritative cursor must
        not re-announce, re-init players, re-schedule seer, or re-emit
        SESSION_STARTED. Same-engine resume is gated by ``_lifecycle_bootstrapped``.
        """
        if self._lifecycle_bootstrapped:
            return

        # Resume path: authoritative state already carries a validated cursor.
        if self.game_state.phase_cursor is not None:
            identity = self._active_ruleset().cursor_identity
            restored = self.game_state.restore_phase_cursor(
                self.game_state.phase_cursor,
                max_days=self.config.max_days,
                expected_ruleset_id=identity["ruleset_id"],
                expected_ruleset_version=identity["ruleset_version"],
            )
            self.game_state.day = restored["day"]
            self._lifecycle_bootstrapped = True
            return

        self.logger.info("=== TraitorSim Game Starting ===")

        # Initialize players only when roster is empty (fresh game). Resume
        # paths keep the already reconstructed authoritative roster.
        if not self.game_state.players:
            self._initialize_players()

        # Initialization deliberately clears transient mechanics state. Install
        # the sole director-configured Seer authority only after that reset and
        # before any announcement, event, phase, or day execution.
        if self.config.seer_mission_day is not None and not self.game_state.seer_directives:
            self.schedule_seer_directive(day=self.config.seer_mission_day)
        # UK S4: one starting Traitor is the Secret Traitor (director-named, or
        # a recorded draw) before any announcement or night.
        self._ensure_secret_traitor()
        # D1: unless the director scheduled it, her power ends on day 4.
        self._apply_director_secret_traitor_power_end_policy()

        # Game start announcement
        all_names = [p.name for p in self.game_state.players]
        # The active Secret Traitor is audience-blind: never named to the GM.
        # She is listed with the Faithfuls, so the two lists still cover the
        # whole roster and she cannot be recovered by set difference or count.
        concealed = set(self.game_state.concealed_traitor_ids)
        traitor_names = [
            p.name
            for p in self.game_state.players
            if p.role == Role.TRAITOR and p.id not in concealed
        ]
        faithful_names = [
            p.name
            for p in self.game_state.players
            if p.role == Role.FAITHFUL or p.id in concealed
        ]

        opening = await self.gm.announce_game_start_async(
            all_names, traitor_names, faithful_names
        )
        self.logger.info(f"\n{opening}\n")

        if self.event_bus is None and getattr(self.config, "enable_event_log", True):
            session_override = os.environ.get("TRAITORSIM_SESSION_ID")
            self.event_bus = EventBus(session_id=session_override or None)
            self.logger.info(f"Event log session: {self.event_bus.session_id}")
        # SESSION_STARTED is emitted exactly once per fresh bootstrap.
        self._emit_session_started()

        cursor = initial_cursor(**self._active_ruleset().cursor_identity)
        self.game_state.phase_cursor = cursor.to_dict()
        self.game_state.day = cursor.day

        self._lifecycle_bootstrapped = True
        self._lifecycle_winner = None
        self._lifecycle_result = None

    def _require_ready_or_terminal_cursor(self):
        raw = self.game_state.phase_cursor
        if raw is None:
            raise PhaseGraphError("lifecycle cursor is missing")
        identity = self._active_ruleset().cursor_identity
        return cursor_from_mapping(
            raw,
            max_days=self.config.max_days,
            expected_ruleset_id=identity["ruleset_id"],
            expected_ruleset_version=identity["ruleset_version"],
        )

    def _store_cursor(self, cursor) -> None:
        self.game_state.phase_cursor = cursor.to_dict()
        self.game_state.day = cursor.day

    def _no_murder_final_active(self) -> bool:
        transition = self.game_state.no_murder_final_transition
        return bool(getattr(transition, "active", False))

    async def _execute_lifecycle_node_async(self, cursor) -> None:
        node = cursor.next_node
        try:
            if node == PhaseNode.DAY_START.value:
                await self._run_day_start_async(cursor.day)
            elif node == PhaseNode.OPENING_MISSION.value:
                await self._run_mission_phase_async()
            elif node == PhaseNode.BREAKFAST.value:
                await self._run_breakfast_phase_async()
            elif node == PhaseNode.MISSION.value:
                await self._run_mission_phase_async()
            elif node == PhaseNode.PUBLIC_SOCIAL_DELIBERATION.value:
                await self._run_social_phase_async()
            elif node == PhaseNode.ROUND_TABLE.value:
                await self._run_roundtable_phase_async()
            elif node == PhaseNode.TURRET.value:
                await self._run_turret_phase_async()
            elif node == PhaseNode.FINAL_FIREPIT.value:
                finale_winner = await self._run_final_firepit_async()
                if finale_winner is not None:
                    self._lifecycle_winner = finale_winner
            elif node == PhaseNode.MAX_DAYS_UNRESOLVED.value:
                await self._run_max_days_unresolved_async()
            elif node == PhaseNode.GAME_END.value:
                await self._run_game_end_async()
            else:
                raise PhaseGraphError(f"no engine handler for node {node!r}")
        except Exception:
            # Cursor stays on the failing node (not advanced). No rollback of
            # in-phase side effects — fail closed at this exact boundary.
            self._store_cursor(cursor)
            raise

        has_winner = False
        if node == PhaseNode.FINAL_FIREPIT.value:
            has_winner = self._lifecycle_winner is not None or (
                self.game_state.check_win_condition() is not None
            )
            if not has_winner and self.game_state.finale.winner is not None:
                # finale.winner may be Role enum or string depending on path
                has_winner = True
                fw = self.game_state.finale.winner
                if isinstance(fw, Role):
                    self._lifecycle_winner = fw
                elif isinstance(fw, str):
                    try:
                        self._lifecycle_winner = Role(fw.lower())
                    except ValueError:
                        pass
        elif node == PhaseNode.GAME_END.value:
            # Finalization node does not re-evaluate winner edges.
            has_winner = False

        advanced = advance_cursor(
            cursor,
            completed_node=node,
            has_winner=has_winner,
            no_murder_final_active=self._no_murder_final_active(),
            max_days=self.config.max_days,
        )
        self._store_cursor(advanced)

    async def _run_day_start_async(self, day: int) -> None:
        self.game_state.day = day
        self.logger.info(f"\n{'='*60}")
        self.logger.info(f"DAY {self.game_state.day}")
        self.logger.info(f"{'='*60}\n")
        self._emit_event(EventType.DAY_STARTED, {"day": self.game_state.day})

    async def _run_max_days_unresolved_async(self) -> None:
        """Max-days exhaustion path — exactly once via the graph node."""
        if (
            self.game_state.finale.status is FinaleStatus.UNRESOLVED
            and self.game_state.finale.unresolved_reason == "max_days_without_valid_end"
        ):
            self.game_state.lifecycle_result = "UNRESOLVED"
            self._lifecycle_result = "UNRESOLVED"
            return
        self.logger.warning(f"Game reached max days ({self.config.max_days})")
        self.game_state.mark_finale_unresolved("max_days_without_valid_end")
        self.game_state.phase = GamePhase.ENDED
        self.game_state.add_event(
            "FINALE_UNRESOLVED",
            GamePhase.ENDED.value,
            data={"winner": None, "reason": "max_days_without_valid_end"},
            narrative="The simulation ended without a valid finale condition.",
        )
        self._emit_event(
            EventType.FINALE_UNRESOLVED,
            {"winner": None, "reason": "max_days_without_valid_end"},
        )
        self.game_state.lifecycle_result = "UNRESOLVED"
        self._lifecycle_result = "UNRESOLVED"

    def _authoritative_lifecycle_winner(self) -> Optional[Role]:
        """Derive winner from persisted authoritative state (not engine-private)."""
        checked = self.game_state.check_win_condition()
        if checked is not None:
            return checked
        fw = self.game_state.finale.winner
        if isinstance(fw, Role):
            return fw
        if isinstance(fw, str) and fw:
            try:
                return Role(fw.lower())
            except ValueError:
                return None
        if self.game_state.lifecycle_result in {"FAITHFUL", "TRAITOR"}:
            return Role(self.game_state.lifecycle_result.lower())
        if self._lifecycle_winner is not None:
            return self._lifecycle_winner
        return None

    async def _run_game_end_async(self) -> None:
        """Result finalization: GM finale announcement + GAME_ENDED.

        Cursor remains READY at GAME_END until this handler returns successfully;
        only then does advance_cursor mark COMPLETED. Publication microstate is
        persisted on GameState so retries and fresh engines are exactly-once.
        """
        winner = self._authoritative_lifecycle_winner()
        if winner is None:
            raise PhaseGraphError(
                "GAME_END requires an authoritative winner before finalization"
            )
        winner = self._ensure_finale_ended_published()
        result = winner.value.upper()
        existing_result = self.game_state.lifecycle_result
        if existing_result is not None and existing_result != result:
            raise PhaseGraphError("Persisted lifecycle result conflicts with finale winner")
        self.game_state.restore_lifecycle_authority(
            lifecycle_result=existing_result,
            game_end_announcement_completed=self.game_state.game_end_announcement_completed,
            game_ended_published=self.game_state.game_ended_published,
        )
        self.game_state.lifecycle_result = result
        self._lifecycle_winner = winner
        self._lifecycle_result = result
        self._end_secret_traitor_power_at_game_end()
        survivors = [p.name for p in self.game_state.alive_players]
        active = self._active_ruleset()
        award = active.prize_award(
            self.game_state.prize_pot,
            [(p.id, p.role.value) for p in self.game_state.alive_players],
        )
        self.game_state.prize_award = {
            **award,
            "recipient_ids": list(award["recipient_ids"]),
        }

        if not self.game_state.game_end_announcement_completed:
            if active.prize_beneficiary == "personal":
                finale = await self.gm.announce_finale_async(result, survivors)
            else:
                finale = await self.gm.announce_finale_async(
                    result, survivors, beneficiary=active.prize_beneficiary
                )
            self.logger.info(f"\n{'='*60}")
            self.logger.info(finale)
            self.logger.info(f"{'='*60}\n")
            self.game_state.game_end_announcement_completed = True

        self.game_state.phase = GamePhase.ENDED
        if not self.game_state.game_ended_published:
            payload = {
                "winner": winner.value,
                "survivors": survivors,
                "prize_pot": self.game_state.prize_pot,
            }
            if not self._publish_event_once(EventType.GAME_ENDED, payload):
                raise RuntimeError("GAME_ENDED publication failed before durability")
            self.game_state.game_ended_published = True

    async def _announce_completed_winner_async(self) -> None:
        """Deprecated path kept for any external callers; prefer GAME_END node."""
        await self._run_game_end_async()

    def _finalize_lifecycle_result(self, cursor) -> str:
        if cursor.status == CursorStatus.UNRESOLVED.value:
            persisted = self.game_state.lifecycle_result or "UNRESOLVED"
            self._lifecycle_result = persisted
            return persisted
        if cursor.status == CursorStatus.FAILED.value:
            raise PhaseGraphError(
                f"lifecycle failed at node {cursor.next_node!r} "
                f"(completed_step_count={cursor.completed_step_count})"
            )
        if self.game_state.lifecycle_result:
            self._lifecycle_result = self.game_state.lifecycle_result
            return self.game_state.lifecycle_result
        if self._lifecycle_result:
            return self._lifecycle_result
        winner = self._authoritative_lifecycle_winner()
        if winner is not None:
            return winner.value.upper()
        return "UNRESOLVED"

    async def _run_breakfast_phase_async(self) -> None:
        """Breakfast phase: Announce murder victim."""
        self.game_state.phase = GamePhase.BREAKFAST
        if not self._publish_event_once(
            EventType.PHASE_CHANGED, {"phase": GamePhase.BREAKFAST.value}
        ):
            return
        self.logger.info("--- Breakfast Phase ---")

        pending_id = self.game_state.pending_murder_reveal_player_id
        if pending_id is not None:
            matches = [
                player for player in self.game_state.players if player.id == pending_id
            ]
            if (
                len(matches) != 1
                or matches[0].alive
                or matches[0].name != self.game_state.last_murder_victim
            ):
                self.logger.warning("Malformed pending murder reveal was discarded")
                self.game_state.clear_pending_murder_reveal()
                return
            victim = matches[0]
            narrative = await self.gm.announce_murder_async(
                victim.name, self.game_state.day
            )
            self.logger.info(narrative)

            self.game_state.publicly_revealed_role_ids.add(victim.id)
            self._record_public_day_fact("murder_revealed", victim)
            if not self._publish_murder_reveal_once(victim):
                return

            # Agents reflect on murder
            events = [f"{victim.name} was murdered"]
            await self._parallel_reflection_async(events)

            self.game_state.clear_pending_murder_reveal()
        else:
            # A compatibility name without ID authority is never resolved by name.
            self.game_state.clear_pending_murder_reveal()
            if self.game_state.day > 1:
                self._record_public_day_fact("no_murder", None)
                await self._announce_shield_block_async()
            self.logger.info("No murder last night.")

    async def _announce_shield_block_async(self) -> None:
        """Breakfast clue when last night's murder hit a Shield.

        Everyone learns that a Shield stopped a murder. The holder is named only
        if the Shield was public; a secret holder stays anonymous unless they
        choose to say so at the table.
        """
        night = self.game_state.day - 1
        blocked = [
            grant
            for grant in self.game_state.shield_grants
            if grant.status is ShieldGrantStatus.CONSUMED
            and grant.resolution_day == night
            and grant.resolution_reason == "protected_murder_attempt"
        ]
        if not blocked:
            return
        grant = blocked[0]
        holder = self.game_state.get_player(grant.holder_id)
        public = grant.visibility is ShieldVisibility.PUBLIC
        self._record_public_day_fact(
            "shield_blocked_murder", holder if public else None
        )
        if public and holder is not None:
            event = (
                f"Nobody was murdered last night: the Traitors went for "
                f"{holder.name}, whose Shield protected them."
            )
        else:
            event = (
                "Nobody was murdered last night because a Shield protected the "
                "Traitors' target. The holder has not been named."
            )
        await self._parallel_reflection_async([event])
        if holder is not None and not public:
            remember = getattr(
                getattr(self.player_agents.get(holder.id), "memory_manager", None),
                "add_memory",
                None,
            )
            if callable(remember):
                try:
                    remember(
                        f"Day {self.game_state.day}: your secret Shield saved you; "
                        "the Traitors chose you last night."
                    )
                except Exception:
                    pass

    def _publish_murder_reveal_once(self, victim: Player) -> bool:
        """Publish one Breakfast reveal, including canonical-only recovery."""
        return self._publish_event_once(
            EventType.PLAYER_MURDERED,
            {"player_id": victim.id, "player_name": victim.name},
        )

    def _publish_event_once(
        self, event_type: EventType, payload: Optional[Dict] = None
    ) -> bool:
        """Persist and project one caller-owned semantic publication."""
        if not self.event_bus:
            capture_failed(self)
            return True
        payload = dict(payload or {})
        try:
            before = (
                self.event_bus.events_path.stat().st_size
                if self.event_bus.events_path.exists()
                else 0
            )
            event = self.event_bus.emit_once(
                event_type,
                day=self.game_state.day,
                phase=self.game_state.phase,
                payload=payload,
                knowledge=capture_knowledge_snapshot(self.game_state),
            )
            after = (
                self.event_bus.events_path.stat().st_size
                if self.event_bus.events_path.exists()
                else 0
            )
            if after != before:
                capture_event(self, event)
            self.event_bus.write_snapshot(self._world_projection())
            self.event_bus.write_host_snapshot(self.game_state)
            self._write_host_audit()
            return True
        except Exception as exc:
            self.logger.warning(f"Event log emission failed ({event_type}): {exc}")
            return False

    async def _run_mission_phase_async(self) -> None:
        """Mission phase: Execute mission challenge."""
        if (
            self.game_state.no_murder_final_transition.active
            or self.game_state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise RuntimeError("Missions are unavailable during the final firepit")
        # D1: the Seer directive must exist before today's mission starts.
        self._apply_director_seer_policy()
        self.game_state.phase = GamePhase.MISSION
        self._emit_event(EventType.PHASE_CHANGED, {"phase": GamePhase.MISSION.value})
        self.logger.info("\n--- Mission Phase ---")

        # Select random mission type for variety
        mission_class = random.choice(MISSION_TYPES)
        mission = mission_class(self.game_state, self.config)
        mission_name = MISSION_NAMES.get(mission_class, "Challenge")

        self.logger.info(f"Today's mission: {mission_name}")

        # GM describes mission
        narrative = await self.gm.describe_mission_async(
            mission_name, self.config.mission_difficulty, self.game_state.day
        )
        self.logger.info(narrative)

        # Execute mission
        mission_participant_ids = sorted(
            player.id for player in self.game_state.alive_players
        )
        result = mission.execute()
        directive = self._current_seer_directive_for_mission()
        candidate_selection = self._prepare_seer_candidate_from_mission(
            directive,
            getattr(result, "performance_scores", None),
            mission_participant_ids,
        )
        earnings = getattr(result, "earnings", None)
        if (
            isinstance(earnings, bool)
            or not isinstance(earnings, (int, float))
            or not math.isfinite(earnings)
            or earnings < 0
        ):
            raise ValueError("Mission earnings must be a finite non-negative number")

        # Missions explicitly request zero, one, or many grants. The engine only
        # validates/applies that boundary; it does not invent an acquisition rule.
        shield_requests = self._normalize_mission_shield_requests(result)
        shield_maximum = self._active_ruleset().shield_max_holders
        self._validate_mission_shield_requests(shield_requests, shield_maximum)
        applied_grants = self.game_state.apply_shield_grants(
            shield_requests,
            awarded_day=self.game_state.day,
            maximum_holders=shield_maximum,
            enabled=self._shields_enabled(),
        )

        announced_grant_ids = await self._run_shield_disclosures_async(
            applied_grants or []
        )

        # Update prize pot
        self.game_state.prize_pot += earnings
        scores_for_event = getattr(result, "performance_scores", None) or {}
        succeeded_for_event = bool(scores_for_event) and bool(
            getattr(result, "success", False)
        )
        # Public record only: private Shield holders are never named here.
        self._emit_event(
            EventType.MISSION_COMPLETED,
            {
                "mission_name": mission_name,
                "succeeded": succeeded_for_event,
                "earnings": float(earnings),
                "prize_pot": float(self.game_state.prize_pot),
                "participant_ids": list(mission_participant_ids),
                "public_shield_holder_ids": sorted(
                    {
                        grant.holder_id
                        for grant in (applied_grants or [])
                        if grant.visibility is ShieldVisibility.PUBLIC
                        and grant.grant_id not in announced_grant_ids
                        and grant.holder_id in mission_participant_ids
                    }
                ),
            },
        )
        if directive is not None and candidate_selection is not None:
            self._commit_seer_candidate(directive, candidate_selection)
        # D1: New Blood's pardon goes to today's top mission performer.
        self._apply_director_pardon_policy(
            getattr(result, "performance_scores", None), mission_participant_ids
        )

        # GM announces results
        success_rate = sum(result.performance_scores.values()) / len(
            result.performance_scores
        )
        scores = getattr(result, "performance_scores", None) or {}
        weakest = (
            self.game_state.get_player(min(scores, key=lambda pid: (scores[pid], pid)))
            if len(scores) >= 3 and len(set(scores.values())) > 1
            else None
        )
        self._record_public_day_fact(
            "mission",
            weakest,
            succeeded=succeeded_for_event,
            earnings=float(result.earnings or 0),
        )
        result_narrative = await self.gm.announce_mission_result_async(
            success_rate, result.earnings, self.game_state.day
        )
        self.logger.info(result_narrative)
        self.logger.info(f"Prize pot: ${self.game_state.prize_pot:,.0f}")

        # Agents reflect on mission
        events = [
            f"Mission {'succeeded' if succeeded_for_event else 'failed'}",
            f"${result.earnings:,.0f} added to pot",
        ]
        await self._parallel_reflection_async(events)

    async def _run_shield_disclosures_async(self, grants: List[Any]) -> set:
        """Let each secret Shield holder keep it quiet, tell a few, or announce.

        Returns the grant IDs that were announced (public from now on, but not
        part of the mission's own public award record).
        """
        announced: set = set()
        state = self.game_state
        for grant in grants:
            if grant.visibility is not ShieldVisibility.PRIVATE:
                continue
            state.shield_knowers.setdefault(grant.grant_id, [grant.holder_id])
            agent = self.player_agents.get(grant.holder_id)
            decide = getattr(agent, "decide_shield_disclosure_async", None)
            decision: Any = None
            if decide is not None:
                agent.tool_context["active_shield_offer"] = {"grant_id": grant.grant_id}
                try:
                    decision = await decide(grant_id=grant.grant_id)
                except Exception:
                    decision = None
                finally:
                    agent.tool_context.pop("active_shield_offer", None)
            mode, told = "keep_secret", []
            if isinstance(decision, dict) and decision.get("grant_id") == grant.grant_id:
                mode = decision.get("mode", "keep_secret")
                told = list(decision.get("told_player_ids") or [])
            try:
                audit = apply_shield_disclosure(state, grant.grant_id, mode, told)
            except ValueError:
                audit = apply_shield_disclosure(state, grant.grant_id, "keep_secret", [])
            reasoning = decision.get("reasoning") if isinstance(decision, dict) else None
            audit["reasoning"] = reasoning[:500] if isinstance(reasoning, str) else None
            state.shield_disclosure_history.append({"day": state.day, **audit})
            holder = state.get_player(grant.holder_id)
            if audit["mode"] == "announce":
                announced.add(grant.grant_id)
                self._record_public_day_fact("shield_announced", holder)
            for told_id in audit["told_ids"]:
                told_agent = self.player_agents.get(told_id)
                remember = getattr(
                    getattr(told_agent, "memory_manager", None), "add_memory", None
                )
                if callable(remember) and holder is not None:
                    try:
                        remember(
                            f"Day {state.day}: {holder.name} privately told you they "
                            "won a Shield at the mission (protected from murder tonight)."
                        )
                    except Exception:
                        pass
        return announced

    def _normalize_mission_shield_requests(
        self, result: Any
    ) -> List[ShieldGrantRequest]:
        """Normalize explicit grants and the legacy single-winner boundary."""
        requests = getattr(result, "shield_grants", [])
        if not isinstance(requests, (list, tuple)):
            raise ValueError("Mission Shield grants must be a list or tuple")
        winner = getattr(result, "shield_winner", None)
        if winner is not None:
            if requests:
                raise ValueError("Mission cannot mix shield_winner and shield_grants")
            if not isinstance(winner, str) or not winner:
                raise ValueError("Mission shield_winner must be a player ID")
            visibility = (
                ShieldVisibility.PUBLIC
                if self.config.shield_visibility == "public"
                else ShieldVisibility.PRIVATE
            )
            return [
                ShieldGrantRequest(
                    holder_id=winner,
                    designated_murder_day=self.game_state.day,
                    visibility=visibility,
                )
            ]
        return list(requests)

    def _validate_mission_shield_requests(
        self, requests: List[ShieldGrantRequest], maximum_holders: int
    ) -> None:
        """Validate Shield authority on an isolated state before mission commit."""
        staged = copy.deepcopy(self.game_state)
        staged.voice_emitter = None
        staged.voice_emit_callback = None
        staged.apply_shield_grants(
            requests,
            awarded_day=self.game_state.day,
            maximum_holders=maximum_holders,
            enabled=self._shields_enabled(),
        )

    async def _run_social_phase_async(self) -> None:
        """Social phase: Agents reflect privately. Seer may use power."""
        if (
            self.game_state.no_murder_final_transition.active
            or self.game_state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise RuntimeError("Social phase is unavailable during the final firepit")
        self.game_state.phase = GamePhase.SOCIAL
        self._emit_event(EventType.PHASE_CHANGED, {"phase": GamePhase.SOCIAL.value})
        self.logger.info("\n--- Social Phase ---")

        events = ["Private reflection time"]
        await self._parallel_reflection_async(events)

    def _shields_enabled(self) -> bool:
        """Missions grant Shields only if both the config and the ruleset allow it."""
        return bool(self.config.enable_shields) and self._active_ruleset().shield_enabled

    def schedule_seer_directive(self, *, day: int) -> SeerDirective:
        """Strict host/director boundary for the one relevant mission."""
        ruleset_enabled = self._active_ruleset().seer_enabled
        return self.game_state.schedule_seer_directive(
            day=day, enabled=self.config.enable_seer and ruleset_enabled
        )

    def _current_seer_directive_for_mission(self) -> Optional[SeerDirective]:
        """Return only today's explicitly scheduled, still-pending directive."""
        stale = [
            directive
            for directive in self.game_state.seer_directives
            if directive.status is SeerDirectiveStatus.SCHEDULED
            and directive.day < self.game_state.day
        ]
        if stale:
            stale[0].status = SeerDirectiveStatus.REJECTED
            stale[0].resolution_reason = "stale_directive_missed_mission"
            raise ValueError("Stale Seer directive missed its relevant mission")
        current = [
            directive
            for directive in self.game_state.seer_directives
            if directive.day == self.game_state.day
            and directive.status is SeerDirectiveStatus.SCHEDULED
        ]
        if len(current) > 1:
            raise ValueError("Multiple current Seer directives are invalid")
        return current[0] if current else None

    def _select_seer_candidate_from_mission(
        self,
        directive: SeerDirective,
        performance_scores: object,
        participant_ids: List[str],
    ) -> None:
        """Compatibility helper: validate and commit one candidate directly."""
        selection = self._prepare_seer_candidate_from_mission(
            directive, performance_scores, participant_ids
        )
        if selection is None:
            raise ValueError("A scheduled Seer directive is required")
        self._commit_seer_candidate(directive, selection)

    def _prepare_seer_candidate_from_mission(
        self,
        directive: Optional[SeerDirective],
        performance_scores: object,
        participant_ids: List[str],
    ) -> Optional[Tuple[str, List[str]]]:
        """Validate scores and prepare candidate fields without mutating authority."""
        authoritative = sorted(player.id for player in self.game_state.alive_players)
        expected = sorted(participant_ids)
        if expected != authoritative or not expected:
            raise ValueError("Mission participants are stale or empty")
        if not isinstance(performance_scores, dict) or not performance_scores:
            raise ValueError("Mission scores must be a non-empty mapping")
        if not set(performance_scores).issubset(set(expected)):
            raise ValueError("Mission scores contain a non-participant")
        for player_id, score in performance_scores.items():
            if (
                not isinstance(player_id, str)
                or isinstance(score, bool)
                or not isinstance(score, (int, float))
                or not math.isfinite(score)
            ):
                raise ValueError("Mission scores must be finite non-boolean numbers")
        if directive is None:
            return None
        if set(performance_scores) != set(expected):
            raise ValueError(
                "Relevant mission scores must exactly cover living participants"
            )
        if (
            directive not in self.game_state.seer_directives
            or directive.day != self.game_state.day
            or directive.status is not SeerDirectiveStatus.SCHEDULED
            or self.game_state.phase is not GamePhase.MISSION
        ):
            raise ValueError("Seer directive is stale or in the wrong phase")
        highest = max(performance_scores.values())
        tied = sorted(
            player_id
            for player_id, score in performance_scores.items()
            if score == highest
        )
        return tied[0], tied

    @staticmethod
    def _commit_seer_candidate(
        directive: SeerDirective, selection: Tuple[str, List[str]]
    ) -> None:
        """Commit prepared fields only at the accepted mission-result boundary."""
        candidate_id, tied = selection
        directive.candidate_id = candidate_id
        directive.tied_highest_ids = tied
        directive.tie_policy = "highest_score_then_stable_player_id"
        directive.selection_reason = "highest_individual_performance_score"
        directive.status = SeerDirectiveStatus.CANDIDATE_SELECTED

    def _clear_seer_contexts(self) -> None:
        for player in self.game_state.players:
            player.has_seer = False
        self.game_state.seer_holder = None
        for agent in self.player_agents.values():
            for key in (
                "active_seer_directive",
                "seer_target_result",
                "seer_action_invalid",
            ):
                agent.tool_context.pop(key, None)

    def _seer_fallback_target(self, holder_id: str, allowed: List[str]) -> str:
        return min(
            allowed,
            key=lambda target_id: (
                -(
                    self.game_state.trust_matrix.get_suspicion(holder_id, target_id)
                    if self.game_state.trust_matrix is not None
                    else 0.5
                ),
                target_id,
            ),
        )

    async def _complete_seer_post_banishment_async(
        self, banished_player_id: str
    ) -> None:
        """Vest/use at most once, then enter the no-murder final transition."""
        if self.game_state.phase is not GamePhase.ROUNDTABLE:
            self._clear_seer_contexts()
            raise ValueError("Seer vesting requires the post-banishment Round Table")
        directives = [
            directive
            for directive in self.game_state.seer_directives
            if directive.day == self.game_state.day
            and directive.status is SeerDirectiveStatus.CANDIDATE_SELECTED
        ]
        if not directives:
            self._clear_seer_contexts()
            return
        if len(directives) != 1:
            self._clear_seer_contexts()
            raise ValueError("Exactly one selected Seer directive is required")
        directive = directives[0]
        candidate = self.game_state.get_player(directive.candidate_id or "")
        if candidate is None:
            directive.status = SeerDirectiveStatus.REJECTED
            directive.resolution_reason = "candidate_missing_at_vesting"
            self._clear_seer_contexts()
            raise ValueError("Seer candidate is missing")

        original_directive = copy.deepcopy(directive)
        reveal_appended = False
        self.game_state.no_murder_final_transition.target_roster = (
            self._active_ruleset().finale_contract["target_roster"]
        )
        try:
            self.game_state.validate_no_murder_final_transition_roster(
                reason="seer_post_banishment_complete"
            )
            if not candidate.alive or candidate.id == banished_player_id:
                directive.status = SeerDirectiveStatus.NO_VEST
                directive.resolution_reason = "candidate_banished_no_vest"
            else:
                allowed = sorted(
                    player.id
                    for player in self.game_state.alive_players
                    if player.id != candidate.id
                )
                if not allowed:
                    directive.status = SeerDirectiveStatus.REJECTED
                    directive.resolution_reason = "no_eligible_seer_target"
                    raise ValueError("No eligible Seer target")
                candidate.has_seer = True
                self.game_state.seer_holder = candidate.name
                active = {
                    "directive_id": directive.directive_id,
                    "day": directive.day,
                    "holder_id": candidate.id,
                    "allowed_target_ids": allowed,
                }
                agent = self.player_agents.get(candidate.id)
                submitted: Optional[str] = None
                if agent is not None:
                    agent.tool_context["active_seer_directive"] = dict(active)
                    try:
                        submitted = await agent.choose_seer_target_async(
                            directive.directive_id, candidate.id, allowed
                        )
                    except Exception:
                        submitted = None
                if submitted in allowed:
                    target_id = submitted
                    directive.selection_reason = "submitted_seer_action"
                else:
                    target_id = self._seer_fallback_target(candidate.id, allowed)
                    directive.selection_reason = (
                        "fallback_suspicion_then_stable_player_id"
                    )
                target = self.game_state.get_player(target_id)
                if target is None or not target.alive or target.id == candidate.id:
                    raise RuntimeError("Validated Seer target became stale")
                reveal = {
                    "directive_id": directive.directive_id,
                    "target_player_id": target.id,
                    "role": target.role.value,
                }
                self.game_state.seer_private_knowledge.setdefault(
                    candidate.id, []
                ).append(reveal)
                reveal_appended = True
                directive.selected_target_id = target.id
                directive.private_reveal_result = target.role.value
                directive.resolution_reason = "private_truthful_reveal_completed"
                directive.status = SeerDirectiveStatus.RESOLVED
            self.game_state.activate_no_murder_final_transition(
                reason="seer_post_banishment_complete"
            )
            self.game_state.add_event(
                "SEER_PRIVATE_INTERACTION_COMPLETE",
                "round_table",
                data={"transition": "no_murder_final_sequence"},
                narrative="The private Seer interaction and final transition occurred.",
            )
            self.game_state.seer_history.append(
                SeerHistoryRecord.from_directive(directive)
            )
        except Exception:
            # Before transition activation, a failed private interaction is not a
            # completed use. Restore candidate authority and erase any reveal.
            if not self.game_state.no_murder_final_transition.active:
                directive.status = original_directive.status
                directive.candidate_id = original_directive.candidate_id
                directive.tied_highest_ids = list(original_directive.tied_highest_ids)
                directive.tie_policy = original_directive.tie_policy
                directive.selected_target_id = original_directive.selected_target_id
                directive.private_reveal_result = (
                    original_directive.private_reveal_result
                )
                directive.resolution_reason = original_directive.resolution_reason
                directive.selection_reason = original_directive.selection_reason
                if reveal_appended:
                    reveals = self.game_state.seer_private_knowledge.get(
                        candidate.id, []
                    )
                    if reveals:
                        reveals.pop()
                    if not reveals:
                        self.game_state.seer_private_knowledge.pop(candidate.id, None)
            raise
        finally:
            candidate.has_seer = False
            self.game_state.seer_holder = None
            self._clear_seer_contexts()

    def _apply_traitor_banish_bonus(self, banished_player: Player) -> None:
        """New Blood: add the bonus for a Traitor banished before the finale.

        Called only for a revealed ordinary Round Table banishment, so a
        silent stop-point banishment never moves the pot (that would leak the
        role) and fire banishments never count. The pot never rises above
        ``prize.ceiling``; a bonus that would pass it is capped there.
        """
        active = self._active_ruleset()
        bonus = active.traitor_banish_bonus
        state = self.game_state
        if (
            bonus is None
            or banished_player.role != Role.TRAITOR
            or state.no_murder_final_transition.active
            or state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            return
        before = float(state.prize_pot)
        applied = max(0.0, min(bonus, active.prize_ceiling - before))
        after = before + applied
        state.prize_pot = after
        record = {
            "day": state.day,
            "adjustment": "traitor_banish_bonus",
            "player_id": banished_player.id,
            "bonus": bonus,
            "applied": applied,
            "pot_before": before,
            "pot_after": after,
        }
        state.prize_adjustment_history.append(record)
        state.add_event(
            "PRIZE_ADJUSTMENT",
            GamePhase.ROUNDTABLE.value,
            target=banished_player.id,
            data=dict(record),
            narrative=f"A Traitor was banished: {applied:,.0f} added to the pot.",
        )

    def _seer_entry_exhausted(self) -> bool:
        """Seer-gated profile with no live Seer directive left to open the fire.

        Root cause of the uk_s3 day-14 crash: with no Seer directive (real
        runs had none) the Seer sequence never opens the fire, so ordinary
        Round Tables banished the house down to one player. Once the D1 Seer
        policy has evaluated and no Seer directive is still pending for today
        or later, the fire opens by roster like the other profiles. With the
        policy switched off (explicit-only) the frozen Seer-only entry stays.
        """
        state = self.game_state
        if not self._active_ruleset().seer_enabled or not self._director_policy_evaluated(
            "seer"
        ):
            return False
        for directive in state.seer_directives:
            if directive.status is SeerDirectiveStatus.SCHEDULED and directive.day >= state.day:
                return False
            if (
                directive.status is SeerDirectiveStatus.CANDIDATE_SELECTED
                and directive.day == state.day
            ):
                return False
        return True

    def _enter_finale_at_entry_count(self, *, reason: str) -> bool:
        """Enter the fire when the living roster reaches ``finale.entry_count``.

        Only for rulesets whose finale entry is roster-driven (no Seer
        sequence); uk_s3 keeps its Seer-gated entry unchanged. Returns True
        when the no-murder final transition was activated here.
        """
        active = self._active_ruleset()
        if (
            not (active.finale_entry_by_roster or self._seer_entry_exhausted())
            or self.game_state.no_murder_final_transition.active
            or self.game_state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            return False
        target = active.finale_contract["target_roster"]
        alive = len(self.game_state.alive_players)
        if alive > target or alive < active.finale_contract["minimum_roster"]:
            # Below the minimum the fire cannot open (it would raise); the
            # game runs to max_days unresolved instead of crashing.
            return False
        self.game_state.no_murder_final_transition.target_roster = target
        self.game_state.activate_no_murder_final_transition(reason=reason)
        pardon = self.game_state.pardon_record
        if pardon is not None and pardon["status"] == "granted":
            # The pardon is never usable at the fire.
            pardon["status"] = "expired_finale"
        self.game_state.add_event(
            "FINALE_ENTRY_ROSTER_REACHED",
            GamePhase.FINAL_FIREPIT.value,
            data={"transition": "no_murder_final_sequence", "entry_count": target},
            narrative=f"The living roster reached {target}; the final firepit begins.",
        )
        return True

    async def _run_roundtable_phase_async(self) -> None:
        """Run Round Table mechanics and always clear ephemeral agent context."""
        try:
            await self._run_roundtable_phase_body_async()
        finally:
            self._clear_roundtable_contexts()

    async def _run_roundtable_phase_body_async(self) -> None:
        """Round Table phase: shared deliberation, private ballots, and reveal."""
        if (
            self.game_state.no_murder_final_transition.active
            or self.game_state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise RuntimeError(
                "Ordinary Round Table is unavailable during the final firepit"
            )
        self.game_state.phase = GamePhase.ROUNDTABLE
        # A night murder can bring the roster to the entry count; the fire then
        # replaces this Round Table rather than banishing below the entry count.
        if self._enter_finale_at_entry_count(
            reason="roster_at_finale_entry_count_before_round_table"
        ):
            return
        self._emit_event(EventType.PHASE_CHANGED, {"phase": GamePhase.ROUNDTABLE.value})
        self.logger.info("\n--- Round Table Phase ---")

        transcript = await self._run_public_deliberation_async()
        record_text = getattr(
            self, "_public_record_text", None
        ) or public_record_summary(self.game_state)
        for agent in self.player_agents.values():
            if agent.player.alive:
                agent.tool_context["public_roundtable_transcript"] = [
                    dict(statement) for statement in transcript
                ]
                agent.tool_context["public_record_summary"] = record_text
                agent.tool_context["breakfast_headline"] = breakfast_headline(
                    self.game_state
                )

        # Private ballots begin only after both public passes are complete.
        initial_votes = await self._collect_votes_parallel_async(round_type="ordinary")

        # UK S3 has no Dagger: every authoritative ordinary ballot has unit weight.
        vote_counts = Counter(initial_votes.values())

        if not vote_counts:
            self.logger.warning("No votes were cast. Skipping banishment.")
            self._clear_roundtable_contexts()
            return

        # Resolve any ties (UK/US style: revote among tied, then random fallback)
        banished_id, final_votes, tie_info = await self._resolve_vote_tie_async(
            vote_counts, initial_votes
        )

        # Get player
        banished_player = self.game_state.get_player(banished_id)
        if not banished_player:
            self.logger.error(f"Invalid banished player: {banished_id}")
            self._clear_roundtable_contexts()
            return

        # New Blood pardon: the holder may undo this banishment before the
        # player leaves and before any role reveal.
        if await self._offer_pardon_async(banished_player):
            self.game_state.vote_history.append(final_votes.copy())
            self._emit_vote_completed(final_votes, tie_info)
            await self._parallel_reflection_async(
                [
                    f"{banished_player.name} received the most votes",
                    "The pardon was used: the banishment did not stand",
                ]
            )
            self._clear_roundtable_contexts()
            return

        # Frozen UK S3 authority: ordinary Round Tables always reveal the role.
        # Roster-entry seasons whose reveal stops at the final Round Table
        # (UK S4 broadcast) hide the role of the banishment that brings the
        # living roster to the finale entry count.
        # New Blood's "last banishment before the endgame" is the same stop.
        active_ruleset = self._active_ruleset()
        should_reveal_role = active_ruleset.round_table_reveals_role(
            len(self.game_state.alive_players) - 1
        )

        # Banish player
        banished_player.alive = False
        self.game_state.banished_players.append(banished_player.name)
        if banished_player.role is Role.TRAITOR and should_reveal_role:
            # Host-only trigger for the director recruitment policy. Only a
            # revealed Traitor banishment triggers it: an offer after a silent
            # banishment would tell the house what the role was.
            self.game_state.last_traitor_banishment_day = self.game_state.day
        # UK S4: a banishment that removes her or the last regular ends her
        # power now; the fire may follow without another Turret.
        self._update_secret_traitor_power(include_schedule=False)
        if should_reveal_role:
            self.game_state.publicly_revealed_role_ids.add(banished_player.id)
            self._apply_traitor_banish_bonus(banished_player)
        self._record_public_day_fact(
            "banishment",
            banished_player,
            revealed_role=banished_player.role.value if should_reveal_role else None,
        )

        # GM announces banishment
        final_vote_counts = Counter(final_votes.values())
        if should_reveal_role:
            narrative = await self.gm.announce_banishment_async(
                banished_player.name,
                banished_player.role.value,
                dict(final_vote_counts),
                self.game_state.day,
                banished_id=banished_player.id,
            )
        else:
            # 2025 rule: Don't reveal role in endgame
            narrative = await self.gm.announce_banishment_async(
                banished_player.name,
                "UNKNOWN",  # Role hidden
                dict(final_vote_counts),
                self.game_state.day,
                banished_id=banished_player.id,
            )
            self.logger.info(
                f"🔒 2025 RULE: {banished_player.name}'s role is NOT revealed!"
            )
        self.logger.info(narrative)

        # Record votes in history (for countback tie-breaking)
        self.game_state.vote_history.append(final_votes.copy())
        self._emit_vote_completed(final_votes, tie_info)
        self._emit_event(
            EventType.PLAYER_BANISHED,
            {
                "player_id": banished_player.id,
                "player_name": banished_player.name,
                "role": banished_player.role.value,
                "role_revealed": should_reveal_role,
            },
        )

        await self._complete_seer_post_banishment_async(banished_player.id)
        if not self.game_state.no_murder_final_transition.active:
            self._enter_finale_at_entry_count(
                reason="roster_reached_finale_entry_count"
            )
        if self.game_state.no_murder_final_transition.active:
            self._clear_roundtable_contexts()
            return

        # Agents reflect
        events = [
            f"{banished_player.name} was banished",
            (
                f"They were a {banished_player.role.value.upper()}"
                if should_reveal_role
                else "Their role was not revealed"
            ),
        ]
        if tie_info.get("resolution_type") == "dagger_chest_holder_decides":
            events.append("The runoff deadlock was decided by the dagger holder")
        elif tie_info.get("random_resolution"):
            events.append(
                "The runoff deadlock was resolved by the recorded deterministic random draw"
            )
        elif tie_info.get("revote_triggered"):
            events.append("Revote among tied players decided the banishment")
        await self._parallel_reflection_async(events)
        self._clear_roundtable_contexts()

    def _emit_vote_completed(
        self, final_votes: Dict[str, str], tie_info: Dict[str, Any]
    ) -> None:
        """Publish the day's completed ordinary vote (with or without a banishment)."""
        day = self.game_state.day
        public_vote_explanations = [
            dict(entry)
            for record in self.game_state.ballot_round_history
            if record["day"] == day
            for entry in record["public_explanations"]
        ]
        public_ballot_rounds = [
            dict(record)
            for record in self.game_state.ballot_round_history
            if record["day"] == day
        ]
        self._emit_event(
            EventType.VOTE_COMPLETED,
            {
                "votes": final_votes,
                "vote_counts": dict(Counter(final_votes.values())),
                "revote_triggered": tie_info.get("revote_triggered", False),
                "random_resolution": tie_info.get("random_resolution", False),
                "resolution": tie_info,
                "ballot_rounds": public_ballot_rounds,
                "public_vote_explanations": public_vote_explanations,
            },
        )

    # --- New Blood pardon (banishment.override: pardon) ---------------------

    def grant_pardon(self, *, holder_id: str, day: int) -> Dict[str, Any]:
        """Director boundary: ``holder_id`` won the pardon mission on ``day``.

        Sourced (us-s05-new-blood.yaml): the mission winner may choose whether
        a banishment stands or the banished player remains. Inferred: one
        pardon per game, usable only at that day's ordinary Round Table; the
        mission itself is not modelled.
        """
        if not self._active_ruleset().pardon_enabled:
            raise ValueError("pardon is not enabled by the active ruleset")
        state = self.game_state
        if (
            state.no_murder_final_transition.active
            or state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise ValueError("A pardon cannot be granted after the final transition")
        if state.pardon_record is not None:
            raise ValueError("The pardon has already been granted")
        if not isinstance(day, int) or isinstance(day, bool) or day < max(1, state.day):
            raise ValueError("Pardon day must be a current or future day")
        holder = state.get_player(holder_id) if isinstance(holder_id, str) else None
        if holder is None or not holder.alive:
            raise ValueError("Pardon holder must be a living player")
        state.pardon_record = {
            "holder_id": holder.id,
            "day": day,
            "status": "granted",
            "banished_candidate_id": None,
            "decision_status": None,
        }
        return dict(state.pardon_record)

    async def _offer_pardon_async(self, banished_player: Player) -> bool:
        """Ask the holder whether this banishment stands. True when pardoned.

        Inferred: a missing or malformed answer lets the banishment stand; an
        unused pardon is spent at its Round Table; the holder may pardon any
        player the vote selected, themselves included.
        """
        state = self.game_state
        record = state.pardon_record
        if (
            record is None
            or record["status"] != "granted"
            or not self._active_ruleset().pardon_enabled
        ):
            return False
        if record["day"] != state.day:
            if record["day"] < state.day:
                record["status"] = "expired_unused"
            return False
        holder = state.get_player(record["holder_id"])
        if holder is None or not holder.alive:
            record["status"] = "expired_holder_gone"
            return False
        record["banished_candidate_id"] = banished_player.id
        offer = {"day": state.day, "banished_player_id": banished_player.id}
        agent = self.player_agents.get(holder.id)
        decision: Any = None
        decide = getattr(agent, "decide_pardon_async", None)
        reasoning: Any = None
        if decide is not None:
            agent.tool_context["active_pardon_offer"] = dict(offer)
            try:
                decision = await decide(
                    day=state.day, banished_player_id=banished_player.id
                )
            except Exception:
                decision = None
            finally:
                agent.tool_context.pop("active_pardon_offer", None)
            reasoning = getattr(agent, "last_pardon_reasoning", None)
            if not isinstance(reasoning, str):
                submitted = agent.tool_context.get("pardon_decision_result")
                reasoning = (
                    submitted.get("reasoning") if isinstance(submitted, dict) else None
                )
        if isinstance(decision, bool):
            record["decision_status"] = "submitted"
            # Host-only audit of why the holder chose as they did.
            record["holder_reasoning"] = (
                reasoning.strip()[:500]
                if isinstance(reasoning, str) and reasoning.strip()
                else None
            )
        else:
            decision = False
            record["decision_status"] = "technical_fallback_banishment_stands"
            record["holder_reasoning"] = None
        if not decision:
            record["status"] = "declined"
            return False
        record["status"] = "used"
        record["pardoned_player_id"] = banished_player.id
        self._record_public_day_fact("pardon", banished_player)
        # Public fact: the vote's result was undone. No role is published.
        state.add_event(
            "BANISHMENT_PARDONED",
            GamePhase.ROUNDTABLE.value,
            actor=holder.id,
            target=banished_player.id,
            data={"day": state.day, "role_revealed": False},
            narrative=f"{banished_player.name} was pardoned and remains in the game.",
        )
        self.logger.info(f"{banished_player.name} was pardoned.")
        return True

    def _record_public_day_fact(
        self,
        kind: str,
        player: Optional[Player],
        *,
        revealed_role: Optional[str] = None,
        **public_fields: Any,
    ) -> None:
        """Append one public fact to the role-safe day record (never a hidden role)."""
        entry: Dict[str, Any] = {"day": self.game_state.day, "kind": kind}
        if player is not None:
            entry["player_id"] = player.id
            entry["player_name"] = player.name
        if revealed_role is not None:
            entry["revealed_role"] = revealed_role
        entry.update(public_fields)
        record = getattr(self.game_state, "public_day_record", None)
        if record is None:
            self.game_state.public_day_record = record = []
        if entry not in record:
            record.append(entry)

    def _deliberation_seed(self) -> int:
        """The game's deliberation seed; derived from the roster if never set."""
        seed = getattr(self.game_state, "game_seed", None)
        if seed is None:
            seed = getattr(getattr(self, "config", None), "game_seed", None)
        if seed is None:
            roster = "|".join(
                sorted(f"{p.id}:{p.name}" for p in self.game_state.players)
            )
            seed = int.from_bytes(
                hashlib.sha256(roster.encode("utf-8")).digest()[:4], "big"
            )
        self.game_state.game_seed = seed
        return seed

    def _speaking_order(self, players: List[Player]) -> List[Player]:
        """Seeded per-day order: deterministic for a seed, never ID order by rule."""
        by_id = {player.id: player for player in players}
        return [
            by_id[pid]
            for pid in speaking_order(
                by_id, self._deliberation_seed(), self.game_state.day
            )
        ]

    async def _run_public_deliberation_async(self) -> List[Dict[str, Any]]:
        """Run accusation and defence passes in a seeded per-day speaking order."""
        alive_players = self._speaking_order(list(self.game_state.alive_players))
        transcript: List[Dict[str, Any]] = []
        self._public_record_text = public_record_summary(self.game_state)

        for speaker in alive_players:
            statement = await self._request_public_statement(
                speaker, "accusation", transcript, []
            )
            if statement is not None:
                transcript.append(statement)

        accused = {
            statement["subject_id"]
            for statement in transcript
            if statement["stage"] == "accusation"
            and self.game_state.get_player(statement["subject_id"])
            and self.game_state.get_player(statement["subject_id"]).alive
        }
        accused_ids = [p.id for p in alive_players if p.id in accused]
        for accused_id in accused_ids:
            speaker = self.game_state.get_player(accused_id)
            accusation_ids = [
                statement["statement_id"]
                for statement in transcript
                if statement["stage"] == "accusation"
                and statement["subject_id"] == accused_id
            ]
            statement = await self._request_public_statement(
                speaker, "defence", transcript, accusation_ids
            )
            if statement is not None:
                transcript.append(statement)

        # Quick back-and-forth: an accuser presses, the accused answers.
        for accuser_id, accused_id, _ in exchange_pairs(
            transcript, self._deliberation_seed(), self.game_state.day
        ):
            accuser = self.game_state.get_player(accuser_id)
            accused = self.game_state.get_player(accused_id)
            if not (accuser and accused and accuser.alive and accused.alive):
                continue
            self._in_exchange = True
            try:
                self._exchange_target = accused_id
                press = await self._request_public_statement(
                    accuser, "accusation", transcript, []
                )
                self._exchange_target = None
                if press is None:
                    continue
                transcript.append(press)
                if press["subject_id"] != accused_id:
                    continue
                reply = await self._request_public_statement(
                    accused, "defence", transcript, [press["statement_id"]]
                )
                if reply is not None:
                    transcript.append(reply)
            finally:
                self._in_exchange = False
                self._exchange_target = None

        self.game_state.roundtable_statement_history.extend(transcript)
        return transcript

    async def _request_public_statement(
        self,
        speaker: Player,
        stage: str,
        transcript: List[Dict[str, Any]],
        accusation_ids: List[str],
    ) -> Optional[Dict[str, Any]]:
        """Request, validate, or deterministically replace one public statement.

        Returns None (no statement) only when no valid subject exists, e.g. a
        lone living speaker has nobody to accuse.
        """
        agent = self.player_agents.get(speaker.id)
        candidate: Any = None
        if agent is not None:
            candidate = await self._ask_public_statement(
                agent, stage, transcript, accusation_ids
            )
            # The public tool rejects tool internals once (the model's retry);
            # anything that still gets through is stripped here.
            if self._valid_public_statement_candidate(
                speaker, stage, candidate, accusation_ids
            ) and self._public_text_issues(candidate.get("text")):
                candidate = dict(candidate)
                candidate["text"] = self._sanitise_public(candidate["text"])

        if not self._valid_public_statement_candidate(
            speaker, stage, candidate, accusation_ids
        ):
            candidate = self._fallback_public_statement(speaker, stage, accusation_ids)
        if candidate is None:
            self.logger.info(
                f"  {speaker.name} has no valid subject; no {stage} statement."
            )
            return None

        subject = self.game_state.get_player(candidate["subject_player_id"])
        sequence_index = len(transcript) + 1
        statement = {
            "statement_id": (
                f"roundtable-day-{self.game_state.day}-statement-{sequence_index:03d}"
            ),
            "day": self.game_state.day,
            "sequence_index": sequence_index,
            "stage": stage,
            "speaker_id": speaker.id,
            "speaker_name": speaker.name,
            "subject_id": subject.id,
            "subject_name": subject.name,
            "text": candidate["text"].strip(),
            "responds_to_statement_ids": list(
                candidate.get("responds_to_statement_ids", [])
            ),
        }
        self._emit_event(
            EventType.ROUNDTABLE_STATEMENT,
            {
                "statement_id": statement["statement_id"],
                "stage": statement["stage"],
                "speaker_id": statement["speaker_id"],
                "speaker_name": statement["speaker_name"],
                "subject_id": statement["subject_id"],
                "subject_name": statement["subject_name"],
                "text": statement["text"],
                "responds_to_statement_ids": list(
                    statement["responds_to_statement_ids"]
                ),
            },
        )
        self.logger.info(f"  {speaker.name} about {subject.name}: {statement['text']}")
        return statement

    async def _ask_public_statement(
        self,
        agent: Any,
        stage: str,
        transcript: List[Dict[str, Any]],
        accusation_ids: List[str],
    ) -> Any:
        """One agent request with role-safe public context; never raises."""
        context = agent.tool_context
        context.pop(PUBLIC_INTERNALS_REJECTED, None)
        context["active_roundtable_stage"] = stage
        context["public_roundtable_transcript"] = [
            dict(statement) for statement in transcript
        ]
        context["required_response_statement_ids"] = list(accusation_ids)
        context["public_record_summary"] = getattr(
            self, "_public_record_text", None
        ) or public_record_summary(self.game_state)
        context["breakfast_headline"] = breakfast_headline(self.game_state)
        context["phrases_to_avoid"] = phrases_to_avoid(
            statement["text"] for statement in transcript
        )
        context.pop(PUBLIC_LENGTH_REJECTED, None)
        speaker = getattr(agent, "player", None)
        length = turn_length(
            getattr(speaker, "personality", None),
            stage,
            len(accusation_ids),
            self._deliberation_seed(),
            self.game_state.day,
            getattr(speaker, "id", ""),
        )
        exchange_target = getattr(self, "_exchange_target", None)
        in_exchange = bool(getattr(self, "_in_exchange", False))
        if in_exchange:
            length = "short"
        context["statement_length"] = length
        context["statement_word_budget"] = TURN_BUDGETS[length]
        context["statement_moment"] = "exchange" if in_exchange else None
        context["exchange_target_name"] = (
            self.game_state.get_player(exchange_target).name
            if exchange_target and self.game_state.get_player(exchange_target)
            else None
        )
        context["accusation_tally"] = accusation_tally(transcript)
        context["quiet_players"] = quiet_players(
            getattr(self.game_state, "roundtable_statement_history", []),
            {p.id: p.name for p in self.game_state.alive_players},
        )
        try:
            return await agent.make_public_roundtable_statement_async(
                stage,
                [dict(statement) for statement in transcript],
                accusation_statement_ids=list(accusation_ids),
            )
        except Exception:
            return None
        finally:
            for key in (
                "active_roundtable_stage",
                "public_roundtable_transcript",
                "required_response_statement_ids",
                "roundtable_statement_result",
                "public_record_summary",
                "phrases_to_avoid",
                "statement_length",
                "statement_word_budget",
                "statement_moment",
                "exchange_target_name",
                "accusation_tally",
                "quiet_players",
                PUBLIC_INTERNALS_REJECTED,
                PUBLIC_LENGTH_REJECTED,
            ):
                context.pop(key, None)

    @staticmethod
    def _public_text_issues(text: Any) -> List[str]:
        return find_tool_internals(text)

    @staticmethod
    def _sanitise_public(text: str) -> str:
        return sanitise_public_text(text)

    def _valid_public_statement_candidate(
        self,
        speaker: Player,
        stage: str,
        candidate: Any,
        accusation_ids: List[str],
    ) -> bool:
        if not isinstance(candidate, dict):
            return False
        text = candidate.get("text")
        # Align with canonical replay: non-empty trim, <=500, no C0/DEL.
        if not is_valid_public_statement_text(
            text, max_length=PUBLIC_STATEMENT_TEXT_MAX_LENGTH
        ):
            return False
        subject = self.game_state.get_player(candidate.get("subject_player_id"))
        if subject is None or not subject.alive:
            return False
        response_ids = candidate.get("responds_to_statement_ids", [])
        if not isinstance(response_ids, list) or not all(
            isinstance(statement_id, str) for statement_id in response_ids
        ):
            return False
        if stage == "accusation":
            return subject.id != speaker.id and not response_ids
        return subject.id == speaker.id and response_ids == accusation_ids

    def _fallback_public_statement(
        self, speaker: Player, stage: str, accusation_ids: List[str]
    ) -> Optional[Dict[str, Any]]:
        """Build deterministic role-neutral public text from simulation concern.

        Never raises: with no other living player there is no legal subject
        for an accusation, so it returns None and the statement is skipped.
        """
        if stage == "defence":
            return {
                "subject_player_id": speaker.id,
                "text": "I have heard the concerns and stand by my account of events.",
                "responds_to_statement_ids": list(accusation_ids),
            }
        candidates = [
            player
            for player in self.game_state.alive_players
            if player.id != speaker.id
        ]
        if not candidates:
            return None
        target = getattr(self, "_exchange_target", None)
        pressed = [p for p in candidates if p.id == target]
        if pressed:
            candidates = pressed
        subject = min(
            candidates,
            key=lambda candidate: (
                -(
                    self.game_state.trust_matrix.get_suspicion(speaker.id, candidate.id)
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

    def _clear_roundtable_contexts(self) -> None:
        """Remove non-authoritative public deliberation context from every agent."""
        for agent in self.player_agents.values():
            agent.tool_context.pop("active_roundtable_stage", None)
            agent.tool_context.pop("public_roundtable_transcript", None)
            agent.tool_context.pop("required_response_statement_ids", None)
            agent.tool_context.pop("roundtable_statement_result", None)
            agent.tool_context.pop("public_record_summary", None)
            agent.tool_context.pop("phrases_to_avoid", None)
            agent.tool_context.pop(PUBLIC_INTERNALS_REJECTED, None)
            agent.tool_context.pop(PUBLIC_LENGTH_REJECTED, None)
            agent.tool_context.pop("statement_length", None)
            agent.tool_context.pop("statement_word_budget", None)
            agent.tool_context.pop("active_ballot_round", None)
            agent.tool_context.pop("public_ballot_rounds", None)
            agent.tool_context.pop("vote_result", None)
            agent.tool_context.pop("ballot_action_invalid", None)
            if hasattr(agent, "_last_vote_advisory"):
                delattr(agent, "_last_vote_advisory")
        self._pending_ballot_rounds.clear()
        self._latest_vote_explanations.clear()
        self._public_record_text = None

    def schedule_recruitment_directive(
        self,
        *,
        night: int,
        mode: object,
        target_player_id: str,
        second_target_player_id: Optional[str] = None,
    ) -> RecruitmentDirective:
        """Host/director boundary for explicitly scheduling one recruitment night.

        A ``duel`` names both pleaders and an ``accomplice_trial`` both
        Accomplices (``target_player_id`` and ``second_target_player_id``);
        every other mode names one target.
        """
        if self.config.enable_recruitment:
            try:
                normalized = RecruitmentMode(mode)
            except (TypeError, ValueError):
                normalized = None
            if normalized is not None and not self._active_ruleset().recruitment_mode_enabled(
                normalized
            ):
                raise ValueError(
                    f"{normalized.value} is not enabled by the active ruleset"
                )
        return self.game_state.schedule_recruitment_directive(
            night=night,
            mode=mode,
            target_player_id=target_player_id,
            enabled=self.config.enable_recruitment,
            early_recruit_enabled=self._active_ruleset().early_recruit_enabled,
            duel_enabled=self._active_ruleset().duel_enabled,
            second_target_player_id=second_target_player_id,
            accomplice_trial_enabled=self._active_ruleset().accomplice_trial_enabled,
        )

    def _director_recruitment_policy_enabled(self) -> bool:
        """Policy switch: config on, recruitment on, director-triggered profile.

        D1: uk_s3 (whose contract forbids the general R3 offer) runs the same
        path for the sole-Traitor ultimatum only, under its own switch.
        """
        if not self.config.enable_recruitment:
            return False
        active = self._active_ruleset()
        if active.director_recruitment_policy_applies:
            return bool(getattr(self.config, "director_recruitment_policy", True))
        return active.sole_traitor_ultimatum_policy_applies and bool(
            getattr(self.config, "director_sole_traitor_ultimatum_policy", True)
        )

    async def _apply_director_recruitment_policy_async(self) -> None:
        """Inferred host-only director policy: offer recruitment after a Traitor falls.

        Runs at the start of the Turret, before the night switch. When today's
        Round Table banished a Traitor and Traitors remain, it schedules one
        directive for tonight: ``sole_traitor_ultimatum`` when exactly one
        Traitor is alive (if listed), otherwise ``standard`` (if listed). The
        living Traitors nominate the target through the existing conclave tool
        (``choose_murder_victim_async`` limited to living Faithfuls); most
        nominations wins, a tie or no valid nomination falls back to social
        influence then player ID. Guards: never in the finale, never on a night
        that already has a directive (explicit scheduling wins), at most one
        per night, and at most ``roster.initial_traitors`` policy offers and
        recruits per game. Every evaluation is recorded host-only in
        ``director_recruitment_policy_history``; nothing is published.
        """
        if not self._director_recruitment_policy_enabled():
            return
        state = self.game_state
        if state.last_traitor_banishment_day != state.day:
            return
        ultimatum_only = not self._active_ruleset().director_recruitment_policy_applies
        if ultimatum_only and len(state.alive_traitors) != 1:
            # uk_s3: only "one Traitor remains" triggers an offer (sourced);
            # the general after-banishment seduction stays explicit-only.
            return
        night = state.day
        record: Dict[str, Any] = {
            "night": night,
            "policy": (
                "sole_traitor_ultimatum" if ultimatum_only else "recruitment_after_banishment"
            ),
            "source": "sourced" if ultimatum_only else "inferred",
            "trigger": "traitor_banished_at_round_table",
            "mode": None,
            "status": "skipped",
            "reason": None,
            "nominator_ids": [],
            "nominations": [],
            "eligible_target_ids": [],
            "target_player_id": None,
            "resolution_method": None,
            "directive_id": None,
        }

        def skip(reason: str) -> None:
            record["reason"] = reason
            state.director_recruitment_policy_history.append(record)

        if any(r.get("night") == night for r in state.director_recruitment_policy_history):
            return  # already evaluated tonight (resume/retry): never twice
        if (
            state.no_murder_final_transition.active
            or state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            return skip("finale")
        if any(d.night == night for d in state.recruitment_directives):
            return skip("night_already_scheduled")
        traitors = sorted(state.alive_traitors, key=lambda p: p.id)
        if not traitors:
            return skip("no_living_traitor")
        cap = self._active_ruleset().initial_traitors
        offers = sum(
            1 for r in state.director_recruitment_policy_history if r["status"] == "scheduled"
        )
        if offers >= cap or len(state.recruited_players) >= cap:
            return skip("cap_reached")
        active = self._active_ruleset()
        if len(traitors) == 1:
            mode = RecruitmentMode.SOLE_TRAITOR_ULTIMATUM
        else:
            mode = RecruitmentMode.STANDARD
        record["mode"] = mode.value
        if not active.recruitment_mode_enabled(mode):
            return skip("mode_not_listed")
        eligible = sorted(p.id for p in state.alive_faithful)
        record["eligible_target_ids"] = eligible
        if not eligible:
            return skip("no_eligible_target")

        # UK S4: while the Secret Traitor is concealed, an allowed set of all
        # living Faithfuls would expose her to the regulars by subtraction, so
        # she alone nominates (she already knows the regulars).
        self._ensure_secret_traitor()
        self._update_secret_traitor_power()
        concealed = set(state.concealed_traitor_ids)
        nominators = [p for p in traitors if p.id in concealed] or traitors
        record["nominator_ids"] = [p.id for p in nominators]
        target_id, nominations, method = await self._collect_recruitment_nominations_async(
            nominators, eligible
        )
        record["nominations"] = nominations
        record["resolution_method"] = method
        record["target_player_id"] = target_id
        try:
            directive = self.schedule_recruitment_directive(
                night=night, mode=mode, target_player_id=target_id
            )
        except ValueError as error:
            return skip(f"rejected_by_scheduler: {error}")
        record["status"] = "scheduled"
        record["directive_id"] = directive.directive_id
        state.director_recruitment_policy_history.append(record)

    async def _collect_recruitment_nominations_async(
        self, nominators: List[Player], eligible: List[str]
    ) -> Tuple[str, List[Dict[str, Any]], str]:
        """Each nominator names one recruitment target through the conclave tool.

        Shared by R3 and the D1 recruitment policies. The agent's prompt says
        the conclave is a recruitment (``conclave_purpose``), and every key is
        erased afterwards. Most nominations wins; a tie or no valid nomination
        falls back to social influence, then player ID (the murder conclave
        rule). ``eligible`` must be non-empty.
        """
        nominations: List[Dict[str, Any]] = []
        for traitor in nominators:
            nomination = {"proposer_id": traitor.id, "target_id": None, "status": "missing"}
            agent = self.player_agents.get(traitor.id)
            try:
                if agent is None:
                    raise ValueError("missing nominator agent")
                agent.tool_context["conclave_purpose"] = "recruitment"
                target_id = await agent.choose_murder_victim_async(
                    allowed_target_ids=list(eligible),
                    prior_proposals=[
                        {"proposer_id": n["proposer_id"], "target_id": n["target_id"]}
                        for n in nominations
                    ],
                )
                nomination["target_id"] = target_id
                if target_id is not None:
                    nomination["status"] = "valid" if target_id in eligible else "invalid"
            except Exception:
                nomination["status"] = "error"
            finally:
                if agent is not None:
                    agent.tool_context.pop("allowed_murder_target_ids", None)
                    agent.tool_context.pop("prior_murder_proposals", None)
                    agent.tool_context.pop("murder_choice", None)
                    agent.tool_context.pop("conclave_purpose", None)
            nominations.append(nomination)
        counts = Counter(n["target_id"] for n in nominations if n["status"] == "valid")
        leaders = (
            sorted(pid for pid, c in counts.items() if c == max(counts.values()))
            if counts
            else []
        )
        if len(leaders) == 1:
            return leaders[0], nominations, "nomination_count"
        target_id = self._highest_threat_target(leaders or list(eligible))
        method = (
            "nomination_count_then_social_influence_then_player_id"
            if leaders
            else "all_invalid_fallback_social_influence_then_player_id"
        )
        return target_id, nominations, method

    # --- D1 director boundary policies (host-only, bounded, once per game) ---
    #
    # Each policy stands in for a director call that real runs never made.
    # It fires at most once per game, only when the active profile enables the
    # mechanic, its GameConfig switch is on, and no explicit call already
    # scheduled it (explicit scheduling always wins). Every evaluation is
    # recorded host-only in ``GameState.director_policy_history``; nothing new
    # is published. See docs/rulesets.md "Director boundary policies (D1)".

    # Sources (episode -> engine day/night: one episode per day, inferred).
    SEER_POLICY_SOURCE = (
        "uk-s03.yaml (fan-wiki): Seer from the biggest personal bank at the "
        "episode-11 mission, meeting after that banishment, before the final "
        "Round Table"
    )
    PARDON_POLICY_DAY = 8
    PARDON_POLICY_SOURCE = (
        "Gold Derby / NBC Insider, New Blood episode 8 (press): the player with "
        "the most gold in the day's mission won the Power of the Pardon"
    )
    SECRET_TRAITOR_POWER_END_DAY = 4
    SECRET_TRAITOR_POWER_END_SOURCE = (
        "Wikipedia UK series 4 (fan-wiki): Fiona was hidden until episode 4, "
        "when she became a normal Traitor"
    )
    ACCOMPLICE_TRIAL_NIGHT = 3
    ACCOMPLICE_TRIAL_SOURCE = (
        "us-s05-new-blood.yaml (fan-wiki): Katie joined and Xavier was "
        "murdered via the Accomplice trial in episode 3"
    )
    EARLY_RECRUIT_SOURCE = (
        "ie-s02.yaml (fan-wiki): night one, Edelle recruited and picks the murder"
    )
    DUEL_SOURCE = (
        "uk-celebrity-s02.yaml (fan-wiki): opening night, the two Traitors "
        "pick two Faithfuls to plead"
    )

    def _director_policy_switch(self, name: str) -> bool:
        return bool(getattr(self.config, name, True))

    def _director_policy_evaluated(self, policy: str) -> bool:
        """True once the policy fired or was finally skipped.

        A night already holding another directive is not final: the policy
        retries on a later night (at most one evaluation per day).
        """
        day = self.game_state.day
        return any(
            r.get("policy") == policy
            and (r.get("reason") != "night_already_scheduled" or r.get("day") == day)
            for r in self.game_state.director_policy_history
        )

    def _new_director_policy_record(
        self, policy: str, *, source: str, provenance: str, **fields: Any
    ) -> Dict[str, Any]:
        record: Dict[str, Any] = {
            "policy": policy,
            "day": self.game_state.day,
            "source": source,
            "provenance": provenance,
            "status": "skipped",
            "reason": None,
        }
        record.update(fields)
        self.game_state.director_policy_history.append(record)
        return record

    def _in_final_sequence(self) -> bool:
        state = self.game_state
        return (
            state.no_murder_final_transition.active
            or state.finale.status is not FinaleStatus.NOT_STARTED
        )

    def _apply_director_seer_policy(self) -> None:
        """uk_s3: schedule the one Seer mission for the last pre-fire day.

        Without a Seer directive a Seer-gated profile never reaches the fire
        (the day-14 lone-survivor crash). Fires on the first mission where the
        living roster is at most ``finale.entry_count + 1``, so that day's
        banishment brings the house to the final four and the Seer meeting
        happens before the final Round Table. The candidate is the existing
        mechanic: highest individual mission score, then player ID.
        """
        active = self._active_ruleset()
        if (
            not active.seer_enabled
            or not self.config.enable_seer
            or not self._director_policy_switch("director_seer_policy")
            or self._director_policy_evaluated("seer")
        ):
            return
        state = self.game_state
        contract = active.finale_contract
        alive = len(state.alive_players)
        if alive > contract["target_roster"] + 1:
            return
        record = self._new_director_policy_record(
            "seer",
            # The show's episode-11 mission maps to "the house is one above the
            # final four" here: the trigger itself is an engine inference.
            source="inferred",
            provenance=self.SEER_POLICY_SOURCE,
            selection_source="sourced",
            selection_rule="highest_individual_mission_score_then_player_id",
            living_roster=alive,
            directive_id=None,
        )
        if state.seer_directives:
            record["reason"] = "already_scheduled"
            return
        if self._in_final_sequence():
            record["reason"] = "finale"
            return
        if alive - 1 < contract["minimum_roster"]:
            record["reason"] = "roster_below_minimum"
            return
        try:
            directive = self.schedule_seer_directive(day=state.day)
        except ValueError as error:
            record["reason"] = f"rejected_by_scheduler: {error}"
            return
        record["status"] = "scheduled"
        record["directive_id"] = directive.directive_id

    def _apply_director_pardon_policy(
        self, performance_scores: object, participant_ids: List[str]
    ) -> None:
        """New Blood: the day's top mission performer wins the pardon (day 8)."""
        if (
            not self._active_ruleset().pardon_enabled
            or not self._director_policy_switch("director_pardon_policy")
            or self.game_state.day < self.PARDON_POLICY_DAY
            or self._director_policy_evaluated("pardon")
        ):
            return
        state = self.game_state
        record = self._new_director_policy_record(
            "pardon",
            source="sourced",
            provenance=self.PARDON_POLICY_SOURCE,
            selection_source="sourced",
            selection_rule="highest_individual_mission_score_then_player_id",
            holder_id=None,
        )
        if state.pardon_record is not None:
            record["reason"] = "already_granted"
            return
        if self._in_final_sequence():
            record["reason"] = "finale"
            return
        alive = {p.id for p in state.alive_players}
        scores = {
            pid: score
            for pid, score in (
                performance_scores.items() if isinstance(performance_scores, dict) else ()
            )
            if pid in alive and pid in participant_ids
        }
        if not scores:
            record["reason"] = "no_mission_scores"
            return
        holder_id = min(scores, key=lambda pid: (-scores[pid], pid))
        try:
            self.grant_pardon(holder_id=holder_id, day=state.day)
        except ValueError as error:
            record["reason"] = f"rejected_by_scheduler: {error}"
            return
        record["status"] = "granted"
        record["holder_id"] = holder_id

    def _apply_director_secret_traitor_power_end_policy(self) -> None:
        """UK S4: the regulars' secret mission ends her power on day 4."""
        if (
            not self._active_ruleset().secret_traitor_enabled
            or not self._director_policy_switch(
                "director_secret_traitor_power_end_policy"
            )
            or self._director_policy_evaluated("secret_traitor_power_end")
        ):
            return
        state = self.game_state
        record = self._new_director_policy_record(
            "secret_traitor_power_end",
            source="sourced",
            provenance=self.SECRET_TRAITOR_POWER_END_SOURCE,
            selection_source=None,
            selection_rule=None,
            power_end_day=None,
        )
        if state.secret_traitor_power_end_day is not None:
            record["reason"] = "already_scheduled"
            return
        day = max(self.SECRET_TRAITOR_POWER_END_DAY, state.day)
        try:
            self.schedule_secret_traitor_power_end(day=day)
        except ValueError as error:
            record["reason"] = f"rejected_by_scheduler: {error}"
            return
        record["status"] = "scheduled"
        record["power_end_day"] = day

    async def _apply_director_night_policies_async(self) -> None:
        """D1 recruitment policies with sourced nights; run before R3."""
        if not self.config.enable_recruitment or self._in_final_sequence():
            return
        await self._apply_director_night_one_recruit_policy_async()
        await self._apply_director_accomplice_trial_policy_async()

    async def _apply_director_night_one_recruit_policy_async(self) -> None:
        """IE S2 night-one recruit or UK Celebrity S2 night-one duel."""
        state = self.game_state
        if state.day != 1:
            return
        active = self._active_ruleset()
        if active.early_recruit_enabled:
            policy, switch = "early_recruit", "director_early_recruit_policy"
            mode, provenance = RecruitmentMode.EARLY_RECRUIT_CHOOSES_MURDER, self.EARLY_RECRUIT_SOURCE
        elif active.duel_enabled:
            policy, switch = "duel", "director_duel_policy"
            mode, provenance = RecruitmentMode.DUEL, self.DUEL_SOURCE
        else:
            return
        if not self._director_policy_switch(switch) or self._director_policy_evaluated(policy):
            return
        await self._schedule_policy_recruitment_async(
            policy, mode, provenance, nominators=sorted(state.alive_traitors, key=lambda p: p.id)
        )

    async def _apply_director_accomplice_trial_policy_async(self) -> None:
        """New Blood: the original Traitors run the Accomplice trial on night 3."""
        state = self.game_state
        if (
            not self._active_ruleset().accomplice_trial_enabled
            or state.day < self.ACCOMPLICE_TRIAL_NIGHT
            or not self._director_policy_switch("director_accomplice_trial_policy")
            or self._director_policy_evaluated("accomplice_trial")
        ):
            return
        traitors = sorted(state.alive_traitors, key=lambda p: p.id)
        originals = [p for p in traitors if not p.was_recruited] or traitors
        await self._schedule_policy_recruitment_async(
            "accomplice_trial",
            RecruitmentMode.ACCOMPLICE_TRIAL,
            self.ACCOMPLICE_TRIAL_SOURCE,
            nominators=originals,
        )

    async def _schedule_policy_recruitment_async(
        self,
        policy: str,
        mode: RecruitmentMode,
        provenance: str,
        *,
        nominators: List[Player],
    ) -> None:
        """Traitors nominate the target(s); then the directive goes through the
        ordinary scheduler. Pair modes take two nomination rounds (the second
        excludes the first pick). Explicit directives win: a directive already
        on tonight, or any directive of the same mode, skips the policy."""
        state = self.game_state
        record = self._new_director_policy_record(
            policy,
            source="sourced",
            provenance=provenance,
            # Every source names the Traitors as the choosers (duel pleaders,
            # Accomplices, Edelle); nominations reuse the conclave tool.
            selection_source="sourced",
            selection_rule="traitor_nominations_then_social_influence_then_player_id",
            night=state.day,
            mode=mode.value,
            nominator_ids=[p.id for p in nominators],
            nominations=[],
            target_player_ids=[],
            directive_id=None,
        )
        if any(d.night == state.day for d in state.recruitment_directives):
            record["reason"] = "night_already_scheduled"
            return
        if any(d.mode is mode for d in state.recruitment_directives):
            record["reason"] = "mode_already_scheduled"
            return
        if not nominators:
            record["reason"] = "no_living_traitor"
            return
        pair = mode in (RecruitmentMode.DUEL, RecruitmentMode.ACCOMPLICE_TRIAL)
        eligible = sorted(p.id for p in state.alive_faithful)
        if len(eligible) < (2 if pair else 1):
            record["reason"] = "no_eligible_target"
            return
        targets: List[str] = []
        for _ in range(2 if pair else 1):
            remaining = [pid for pid in eligible if pid not in targets]
            target_id, nominations, method = await self._collect_recruitment_nominations_async(
                nominators, remaining
            )
            targets.append(target_id)
            record["nominations"].append(
                {"round": len(targets), "nominations": nominations, "resolution_method": method}
            )
        record["target_player_ids"] = list(targets)
        try:
            directive = self.schedule_recruitment_directive(
                night=state.day,
                mode=mode,
                target_player_id=targets[0],
                second_target_player_id=targets[1] if pair else None,
            )
        except ValueError as error:
            record["reason"] = f"rejected_by_scheduler: {error}"
            return
        record["status"] = "scheduled"
        record["directive_id"] = directive.directive_id

    def _clear_recruitment_contexts(self) -> None:
        """Erase every private offer/result key from every contestant agent."""
        for agent in self.player_agents.values():
            agent.tool_context.pop("active_recruitment_offer", None)
            agent.tool_context.pop("recruitment_offer", None)
            agent.tool_context.pop("recruitment_decision_result", None)

    async def _resolve_night_async(self) -> None:
        """Authoritative exclusive switch between ordinary murder and recruitment."""
        if (
            self.game_state.no_murder_final_transition.active
            or self.game_state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise RuntimeError(
                "Ordinary night is unavailable at the final-firepit boundary"
            )
        pending = [
            directive
            for directive in self.game_state.recruitment_directives
            if directive.status is RecruitmentStatus.PENDING
        ]
        stale = [
            directive for directive in pending if directive.night < self.game_state.day
        ]
        if stale:
            stale[0].status = RecruitmentStatus.REJECTED
            stale[0].resolution = {"status": "rejected_stale_directive"}
            raise ValueError("Stale recruitment directive cannot be executed")
        current = [
            directive for directive in pending if directive.night == self.game_state.day
        ]
        # UK S4: settle the Secret Traitor's power before this night's murder
        # mode is chosen (shortlist while active, conclave afterwards).
        self._ensure_secret_traitor()
        self._update_secret_traitor_power()
        if len(current) > 1:
            raise ValueError(
                "Multiple recruitment directives exist for the current night"
            )
        if not current:
            await self._run_ordinary_murder_async()
            return
        await self._resolve_recruitment_directive_async(current[0])

    async def _resolve_recruitment_directive_async(
        self, directive: RecruitmentDirective
    ) -> None:
        """Validate and resolve one private offer without partial state mutation."""
        if (
            self.game_state.no_murder_final_transition.active
            or self.game_state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            if isinstance(directive, RecruitmentDirective):
                directive.status = RecruitmentStatus.REJECTED
                directive.resolution = {
                    "status": "cancelled_no_murder_final_transition"
                }
            self._clear_recruitment_contexts()
            raise ValueError("Recruitment cannot resolve after the final transition")
        if not isinstance(directive, RecruitmentDirective):
            self._clear_recruitment_contexts()
            raise ValueError("Malformed recruitment directive")
        if directive.status is not RecruitmentStatus.PENDING:
            self._clear_recruitment_contexts()
            raise ValueError("Recruitment directive is not pending")
        if not self.config.enable_recruitment:
            directive.status = RecruitmentStatus.REJECTED
            directive.resolution = {"status": "rejected_disabled"}
            self._clear_recruitment_contexts()
            raise ValueError("Recruitment is disabled")
        if directive.night != self.game_state.day:
            directive.status = RecruitmentStatus.REJECTED
            directive.resolution = {"status": "rejected_wrong_night"}
            self._clear_recruitment_contexts()
            raise ValueError("Recruitment directive is not for the current night")
        try:
            if (
                not isinstance(directive.night, int)
                or isinstance(directive.night, bool)
                or not isinstance(directive.mode, RecruitmentMode)
                or not isinstance(directive.target_player_id, str)
                or not directive.target_player_id
                or directive.resolution is not None
            ):
                raise ValueError("Recruitment directive fields are malformed")
            mode = RecruitmentMode(directive.mode)
            expected_id = recruitment_directive_id(
                directive.night,
                mode,
                directive.target_player_id,
                directive.second_target_player_id,
            )
            if directive.directive_id != expected_id:
                raise ValueError("Recruitment directive ID is malformed")
            if not self._active_ruleset().recruitment_mode_enabled(mode):
                raise ValueError(f"{mode.value} is not enabled by the active ruleset")
            if mode is RecruitmentMode.EARLY_RECRUIT_CHOOSES_MURDER and (
                not self._active_ruleset().early_recruit_enabled or directive.night != 1
            ):
                raise ValueError(
                    "early_recruit_chooses_murder needs the ruleset mode on night one"
                )
            if mode is RecruitmentMode.DUEL and (
                not self._active_ruleset().duel_enabled or directive.night != 1
            ):
                raise ValueError("duel needs the ruleset mode on night one")
            if (
                mode is RecruitmentMode.ACCOMPLICE_TRIAL
                and not self._active_ruleset().accomplice_trial_enabled
            ):
                raise ValueError("accomplice_trial needs the ruleset mode")
            if mode in PAIR_RECRUITMENT_MODES:
                pleaders = self.game_state._validate_duel_pleaders(
                    [directive.target_player_id, directive.second_target_player_id],
                    mode,
                )
            elif directive.second_target_player_id is not None:
                raise ValueError(
                    "Only a duel or accomplice trial names a second recruitment target"
                )
            else:
                target = self.game_state._validate_recruitment_participants(
                    mode, directive.target_player_id
                )
        except (TypeError, ValueError) as error:
            directive.status = RecruitmentStatus.REJECTED
            directive.resolution = {"status": "rejected_runtime_validation"}
            self._clear_recruitment_contexts()
            raise ValueError(f"Invalid recruitment target or directive: {error}")

        duel_record: Optional[Dict[str, Any]] = None
        if mode in PAIR_RECRUITMENT_MODES:
            # The Traitors choose which candidate they recruit; the other is the
            # night's murder victim. Only the chosen candidate gets the offer.
            target, reject, duel_record = await self._choose_duel_recruit_async(
                directive, pleaders, mode
            )

        agent = self.player_agents.get(target.id)
        candidate: Any = None
        offer = {
            "directive_id": directive.directive_id,
            "night": directive.night,
            "mode": mode.value,
            "target_player_id": target.id,
        }
        if agent is not None:
            agent.tool_context["active_recruitment_offer"] = dict(offer)
            agent.tool_context["recruitment_offer"] = dict(offer)
            try:
                candidate = await agent.decide_recruitment_async(
                    mode.value, directive.directive_id, directive.night
                )
            except Exception:
                candidate = None
        try:
            valid = self._valid_recruitment_decision(candidate, directive)
            if valid:
                decision = candidate["decision"]
                reasoning = candidate["reasoning"].strip()[:500]
                decision_status = (
                    "technical_fallback"
                    if candidate.get("decision_status") == "technical_fallback"
                    else "submitted"
                )
            else:
                # Documented role-neutral deterministic fallback by path only.
                # A duel pleader asked to be recruited and an Accomplice
                # trialled for the turret, so the fallback accepts.
                decision = mode in (
                    RecruitmentMode.SOLE_TRAITOR_ULTIMATUM,
                    RecruitmentMode.DUEL,
                    RecruitmentMode.ACCOMPLICE_TRIAL,
                )
                reasoning = "Deterministic mode fallback applied."
                decision_status = "technical_fallback"

            prior_role = target.role.value
            if decision:
                target.role = Role.TRAITOR
                target.was_recruited = True
                if target.name not in self.game_state.recruited_players:
                    self.game_state.recruited_players.append(target.name)

            history = {
                "directive": directive.to_dict(),
                "target_player_id": target.id,
                "target_name": target.name,
                "prior_role": prior_role,
                "final_role": target.role.value,
                "decision": decision,
                "reasoning": reasoning,
                "decision_status": decision_status,
                "night_path": None,
                "murder_resolution": None,
                "shield_resolution": [],
            }

            if mode is RecruitmentMode.STANDARD:
                history["night_path"] = "standard_recruitment_no_murder"
                self.game_state.clear_pending_murder_reveal()
                history["shield_resolution"] = (
                    self.game_state.resolve_shields_for_murder_cycle(
                        self.game_state.day,
                        None,
                        no_attempt_reason="recruitment_replaced_ordinary_murder",
                    )
                )
            elif mode in PAIR_RECRUITMENT_MODES:
                # Recruit plus murder: the rejected candidate is murdered whether
                # or not the chosen one accepts (decline is unsourced).
                assert duel_record is not None
                if mode is RecruitmentMode.DUEL:
                    prefix = "duel"
                    history["duel_pleader_ids"] = list(directive.pleader_ids)
                else:
                    prefix = "accomplice"
                    history["accomplice_candidate_ids"] = list(directive.pleader_ids)
                history["night_path"] = (
                    f"{prefix}_recruit_accepted_reject_murdered"
                    if decision
                    else f"{prefix}_recruit_declined_reject_murdered"
                )
                self._resolve_duel_reject_murder(reject, duel_record)
                history["murder_resolution"] = duel_record
                history["shield_resolution"] = duel_record.get("shield_resolution", [])
                if duel_record["resolution_status"] == "shield_protected":
                    history["night_path"] += "_shield_protected"
            elif mode is RecruitmentMode.EARLY_RECRUIT_CHOOSES_MURDER:
                # Recruit plus murder: the night's murder still happens. An
                # accepting recruit alone picks it from the original Traitors'
                # shortlist; a decline (unsourced) leaves an ordinary night.
                before = len(self.game_state.murder_decision_history)
                if decision:
                    history["night_path"] = "early_recruit_chooses_murder"
                    # Sourced (ie-s02.yaml): she does not meet the others at
                    # the first conclave. Her role view lists no teammates
                    # until this night's murder is resolved.
                    self.game_state.unmet_recruit_ids = [target.id]
                    try:
                        await self._run_early_recruit_murder_async(target)
                    finally:
                        self.game_state.unmet_recruit_ids = []
                else:
                    history["night_path"] = "early_recruit_declined_ordinary_murder"
                    await self._run_ordinary_murder_async()
                if len(self.game_state.murder_decision_history) != before + 1:
                    raise RuntimeError("Early-recruit murder did not resolve once")
                history["murder_resolution"] = self.game_state.murder_decision_history[
                    -1
                ]
                history["shield_resolution"] = history["murder_resolution"].get(
                    "shield_resolution", []
                )
            elif decision:
                history["night_path"] = "ultimatum_accept_collaborative_murder"
                before = len(self.game_state.murder_decision_history)
                await self._run_ordinary_murder_async()
                if len(self.game_state.murder_decision_history) != before + 1:
                    raise RuntimeError(
                        "Collaborative murder resolver did not resolve once"
                    )
                history["murder_resolution"] = self.game_state.murder_decision_history[
                    -1
                ]
                history["shield_resolution"] = history["murder_resolution"].get(
                    "shield_resolution", []
                )
            else:
                await self._resolve_ultimatum_decline_murder(target, history)

            directive.status = RecruitmentStatus.RESOLVED
            directive.resolution = {
                "decision": decision,
                "decision_status": decision_status,
                "night_path": history["night_path"],
            }
            history["directive"] = directive.to_dict()
            self.game_state.recruitment_history.append(history)
            self.game_state.add_event(
                "RECRUITMENT",
                "turret",
                data={"visibility": "public_safe"},
                narrative="A private night offer was resolved.",
            )
            self.logger.info("A private night offer was resolved.")
        finally:
            self._clear_recruitment_contexts()

    @staticmethod
    def _valid_recruitment_decision(
        candidate: Any, directive: RecruitmentDirective
    ) -> bool:
        if not isinstance(candidate, dict):
            return False
        reasoning = candidate.get("reasoning")
        return (
            candidate.get("directive_id") == directive.directive_id
            and candidate.get("mode") == directive.mode.value
            and isinstance(candidate.get("decision"), bool)
            and isinstance(reasoning, str)
            and bool(reasoning.strip())
            and len(reasoning.strip()) <= 500
        )

    async def _resolve_ultimatum_decline_murder(
        self, target: Player, history: Dict[str, Any]
    ) -> None:
        """Apply the one immediate, Shield-aware join-or-die murder attempt."""
        protecting_grant = self.game_state.active_shield_grant_for(
            target.id, self.game_state.day
        )
        history["shield_resolution"] = self.game_state.resolve_shields_for_murder_cycle(
            self.game_state.day, target.id
        )
        if protecting_grant is not None:
            self.game_state.clear_pending_murder_reveal()
            history["night_path"] = "ultimatum_decline_shield_protected"
            self.game_state.add_event(
                "SHIELD_PROTECTED",
                "turret",
                data={"visibility": "public_safe"},
                narrative="A Shield prevented a murder attempt.",
            )
            return
        target.alive = False
        self.game_state.murdered_players.append(target.name)
        self.game_state.set_pending_murder_reveal(target.id)
        history["night_path"] = "ultimatum_decline_target_murdered"

    async def _run_turret_phase_async(self) -> None:
        """Enter the Turret and resolve exactly one authoritative night path."""
        if (
            self.game_state.no_murder_final_transition.active
            or self.game_state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise RuntimeError("Turret is unavailable at the final-firepit boundary")
        self.game_state.phase = GamePhase.TURRET
        self._emit_event(EventType.PHASE_CHANGED, {"phase": GamePhase.TURRET.value})
        self.logger.info("\n--- Turret Phase ---")

        try:
            # Sourced-timing D1 policies first; R3 then sees their directive
            # and never doubles a night.
            await self._apply_director_night_policies_async()
            await self._apply_director_recruitment_policy_async()
            await self._resolve_night_async()
        finally:
            self._clear_recruitment_contexts()

    async def _run_ordinary_murder_async(self) -> None:
        """Unchanged B2a collaborative murder authority, reusable after acceptance."""
        if (
            self.game_state.no_murder_final_transition.active
            or self.game_state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise RuntimeError("Ordinary murder is unavailable after final transition")
        # Per-phase murder mode: while the Secret Traitor's power lasts, every
        # murder is her shortlist plus the regular Traitors' pick.
        if self.current_murder_mode() == "shortlist":
            await self._run_shortlist_murder_async()
            return

        alive_traitor_players = sorted(
            self.game_state.alive_traitors,
            key=lambda player: player.id,
        )
        alive_faithful = [
            player
            for player in self.game_state.alive_players
            if player.role == Role.FAITHFUL
        ]

        if not alive_traitor_players:
            self.logger.info("No traitors alive to murder.")
            self.game_state.clear_pending_murder_reveal()
            decision = {
                "day": self.game_state.day,
                "living_traitor_proposer_ids": [],
                "proposals": [],
                "eligible_target_ids": sorted(player.id for player in alive_faithful),
                "selected_target_id": None,
                "resolution_method": "no_living_traitor",
            }
            shield_resolution = self.game_state.resolve_shields_for_murder_cycle(
                self.game_state.day,
                None,
                no_attempt_reason="cycle_completed_no_living_traitor",
            )
            if shield_resolution:
                decision["shield_resolution"] = shield_resolution
            self.game_state.murder_decision_history.append(decision)
            return

        death_list = None
        if self.config.enable_death_list and alive_faithful:
            death_list = await self._create_death_list_async(alive_faithful)
            if death_list:
                death_list_names = [
                    self.game_state.get_player(player_id).name
                    for player_id in death_list
                    if self.game_state.get_player(player_id)
                ]
                self.logger.info(f"📜 DEATH LIST: {', '.join(death_list_names)}")
                self.logger.info("   Traitors can ONLY murder from this list!")

        faithful_ids = {player.id for player in alive_faithful}
        eligible_target_ids = sorted(
            faithful_ids
            if death_list is None
            else faithful_ids.intersection(death_list)
        )
        proposer_ids = [player.id for player in alive_traitor_players]
        decision = {
            "day": self.game_state.day,
            "living_traitor_proposer_ids": proposer_ids,
            "proposals": [],
            "eligible_target_ids": eligible_target_ids,
            "selected_target_id": None,
            "resolution_method": "no_eligible_targets",
        }

        if not eligible_target_ids:
            decision["proposals"] = [
                {
                    "proposer_id": proposer_id,
                    "target_id": None,
                    "reasoning": "",
                    "status": "not_requested_no_eligible_targets",
                }
                for proposer_id in proposer_ids
            ]
            self.game_state.murder_decision_history.append(decision)
            self.game_state.clear_pending_murder_reveal()
            shield_resolution = self.game_state.resolve_shields_for_murder_cycle(
                self.game_state.day,
                None,
                no_attempt_reason="cycle_completed_no_eligible_target",
            )
            if shield_resolution:
                decision["shield_resolution"] = shield_resolution
            self.logger.info("No eligible Faithful targets to murder.")
            return

        allowed_targets = set(eligible_target_ids)
        for traitor_player in alive_traitor_players:
            proposal = {
                "proposer_id": traitor_player.id,
                "target_id": None,
                "reasoning": "",
                "status": "missing",
            }
            traitor_agent = self.player_agents.get(traitor_player.id)
            if traitor_agent is None:
                proposal["status"] = "error"
                decision["proposals"].append(proposal)
                continue
            try:
                target_id = await traitor_agent.choose_murder_victim_async(
                    allowed_target_ids=eligible_target_ids,
                    prior_proposals=list(decision["proposals"]),
                )
                proposal["target_id"] = target_id
                proposal["reasoning"] = getattr(
                    traitor_agent,
                    "last_murder_reasoning",
                    traitor_agent.tool_context.get("murder_choice", {}).get(
                        "reasoning", ""
                    ),
                )
                if target_id is not None:
                    proposal["status"] = (
                        "valid" if target_id in allowed_targets else "invalid"
                    )
            except Exception:
                proposal["status"] = "error"
            finally:
                traitor_agent.tool_context.pop("allowed_murder_target_ids", None)
                traitor_agent.tool_context.pop("prior_murder_proposals", None)
            decision["proposals"].append(proposal)

        valid_targets = [
            proposal["target_id"]
            for proposal in decision["proposals"]
            if proposal["status"] == "valid"
        ]
        if valid_targets:
            counts = Counter(valid_targets)
            highest_count = max(counts.values())
            count_winners = [
                target_id
                for target_id, count in counts.items()
                if count == highest_count
            ]
            if len(count_winners) == 1:
                victim_id = count_winners[0]
                decision["resolution_method"] = "proposal_count"
            else:
                victim_id = self._highest_threat_target(count_winners)
                decision["resolution_method"] = (
                    "proposal_count_then_social_influence_then_player_id"
                )
        else:
            victim_id = self._highest_threat_target(eligible_target_ids)
            decision["resolution_method"] = (
                "all_invalid_fallback_social_influence_then_player_id"
            )

        decision["selected_target_id"] = victim_id
        if self._active_ruleset().secret_traitor_enabled:
            decision["mode"] = "conclave"
        self.game_state.murder_decision_history.append(decision)
        victim = self.game_state.get_player(victim_id)
        if victim is None:
            self.game_state.clear_pending_murder_reveal()
            shield_resolution = self.game_state.resolve_shields_for_murder_cycle(
                self.game_state.day,
                None,
                no_attempt_reason="cycle_completed_invalid_target",
            )
            if shield_resolution:
                decision["shield_resolution"] = shield_resolution
            return

        protecting_grant = self.game_state.active_shield_grant_for(
            victim.id, self.game_state.day
        )
        shield_resolution = self.game_state.resolve_shields_for_murder_cycle(
            self.game_state.day, victim.id
        )
        if shield_resolution:
            decision["shield_resolution"] = shield_resolution
        if protecting_grant is not None:
            # This log remains public-safe when the protection grant was private.
            self.logger.info("🛡️  The selected target was PROTECTED by a Shield!")
            self.logger.info("The murder attempt failed!")
            self.game_state.clear_pending_murder_reveal()
            self.game_state.add_event(
                "SHIELD_PROTECTED",
                "turret",
                data={"visibility": "public_safe"},
                narrative="A Shield prevented the murder attempt.",
            )
            return

        victim.alive = False
        self.game_state.murdered_players.append(victim.name)
        self.game_state.set_pending_murder_reveal(victim.id)
        self.logger.info(f"Traitors murdered: {victim.name}")

    # --- UK S4 Secret Traitor and per-phase shortlist murder -----------------

    def designate_secret_traitor(self, player_id: str) -> Dict[str, Any]:
        """Director boundary: name the Secret Traitor before the first night.

        She must be a living starting Traitor, with at least one other living
        Traitor (the regulars). Without a designation the engine draws one
        (``_ensure_secret_traitor``).
        """
        if not self._active_ruleset().secret_traitor_enabled:
            raise ValueError("secret_traitor is not enabled by the active ruleset")
        state = self.game_state
        if state.secret_traitor_record is not None:
            raise ValueError("The Secret Traitor is already designated")
        if state.murder_decision_history or state.day != 1:
            raise ValueError("The Secret Traitor is chosen before the first night")
        candidates = self._secret_traitor_candidates()
        if player_id not in candidates:
            raise ValueError("The Secret Traitor must be a living starting Traitor")
        return self._install_secret_traitor(player_id, selection={"method": "director"})

    def schedule_secret_traitor_power_end(self, *, day: int) -> None:
        """Director boundary: the regulars complete their secret mission on ``day``.

        From that night the Secret Traitor joins the conclave and murder
        reverts to conclave. The secret mission itself is not modelled.
        """
        if not self._active_ruleset().secret_traitor_enabled:
            raise ValueError("secret_traitor is not enabled by the active ruleset")
        if not isinstance(day, int) or isinstance(day, bool) or day < max(1, self.game_state.day):
            raise ValueError("Secret Traitor power end must be a current or future day")
        record = self.game_state.secret_traitor_record
        if record is not None and record.get("power_ended_day") is not None:
            raise ValueError("The Secret Traitor's power has already ended")
        self.game_state.secret_traitor_power_end_day = day
        if record is not None:
            record["scheduled_power_end_day"] = day

    def current_murder_mode(self) -> str:
        """``shortlist`` while the Secret Traitor's power lasts, else ``conclave``."""
        if self._active_ruleset().secret_traitor_enabled and self.game_state.concealed_traitor_ids:
            return "shortlist"
        return "conclave"

    def _secret_traitor_candidates(self) -> List[str]:
        starting = sorted(
            p.id
            for p in self.game_state.players
            if p.alive and p.role is Role.TRAITOR and not p.was_recruited
        )
        return starting if len(starting) >= 2 else []

    def _install_secret_traitor(
        self, player_id: str, *, selection: Dict[str, Any]
    ) -> Dict[str, Any]:
        state = self.game_state
        record = {
            "secret_traitor_id": player_id,
            "selection": selection,
            "scheduled_power_end_day": state.secret_traitor_power_end_day,
            "power_ended_day": None,
            "end_reason": None,
        }
        state.secret_traitor_id = player_id
        state.secret_traitor_active = True
        state.secret_traitor_record = record
        return record

    def _ensure_secret_traitor(self) -> None:
        """Draw the Secret Traitor once if the director has not named one.

        Inferred: a recorded SHA-256 draw among the living starting Traitors.
        """
        if not self._active_ruleset().secret_traitor_enabled:
            return
        state = self.game_state
        if state.secret_traitor_record is not None or not state.players:
            return
        candidates = self._secret_traitor_candidates()
        if not candidates:
            raise RuntimeError("secret_traitor needs at least two living starting Traitors")
        identity = self._active_ruleset().identity
        canonical = {
            "purpose": "secret_traitor",
            "ruleset_id": identity["id"],
            "ruleset_version": identity["version"],
            "candidates": candidates,
        }
        digest = hashlib.sha256(
            json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        index = int(digest, 16) % len(candidates)
        self._install_secret_traitor(
            candidates[index],
            selection={
                "method": "draw",
                "algorithm": "sha256-modulo-index-v1",
                "digest": digest,
                "candidate_order": candidates,
                "selected_index": index,
            },
        )

    def _update_secret_traitor_power(self, *, include_schedule: bool = True) -> None:
        """End the power at the scheduled night, or once she or the regulars are gone.

        ``include_schedule=False`` is used after a banishment: only a departure
        ends the power there; the scheduled day still ends it at that night.
        """
        state = self.game_state
        if not self._active_ruleset().secret_traitor_enabled or not state.secret_traitor_active:
            return
        secret = state.get_player(state.secret_traitor_id or "")
        regulars = [p for p in state.alive_traitors if secret is None or p.id != secret.id]
        reason = None
        if secret is None or not secret.alive or secret.role is not Role.TRAITOR:
            reason = "secret_traitor_eliminated"
        elif not regulars:
            reason = "no_living_regular_traitor"
        elif (
            include_schedule
            and state.secret_traitor_power_end_day is not None
            and state.day >= state.secret_traitor_power_end_day
        ):
            reason = "regular_traitors_completed_secret_mission"
        if reason is None:
            return
        state.secret_traitor_active = False
        record = state.secret_traitor_record
        if record is not None:
            record["power_ended_day"] = state.day
            record["end_reason"] = reason

    def _end_secret_traitor_power_at_game_end(self) -> None:
        """The game is over: she is no longer concealed in the final record."""
        state = self.game_state
        if not self._active_ruleset().secret_traitor_enabled or not state.secret_traitor_active:
            return
        state.secret_traitor_active = False
        record = state.secret_traitor_record
        if record is not None and record.get("power_ended_day") is None:
            record["power_ended_day"] = state.day
            record["end_reason"] = "game_ended"

    async def _run_shortlist_murder_async(self) -> None:
        """UK S4: the Secret Traitor writes a shortlist, the regulars pick one.

        Sourced (uk-s04.yaml): she writes three names and the regular Traitors
        murder one of them. Inferred: the shortlist is three distinct living
        Faithfuls (fewer if fewer remain), built from three successive
        nominations; a missing or illegal nomination falls back to highest
        social influence, then player ID. The regulars see only the shortlist
        IDs, never who wrote it, and pick by the ordinary conclave rule
        (most proposals, then social influence, then player ID). Shields
        resolve as for any murder; a shielded pick is not replaced.
        """
        state = self.game_state
        secret = state.get_player(state.secret_traitor_id or "")
        assert secret is not None
        regulars = sorted(
            (p for p in state.alive_traitors if p.id != secret.id), key=lambda p: p.id
        )
        eligible = sorted(p.id for p in state.alive_players if p.role is Role.FAITHFUL)
        size = min(3, len(eligible))
        decision: Dict[str, Any] = {
            "day": state.day,
            "mode": "shortlist",
            "shortlist_author_id": secret.id,
            "shortlist_nominations": [],
            "shortlist_ids": [],
            "living_traitor_proposer_ids": [p.id for p in regulars],
            "proposals": [],
            "eligible_target_ids": eligible,
            "selected_target_id": None,
            "resolution_method": "no_eligible_targets",
        }
        shortlist: List[str] = []
        agent = self.player_agents.get(secret.id)
        for _ in range(size):
            remaining = [pid for pid in eligible if pid not in shortlist]
            nomination = {"target_id": None, "status": "missing"}
            try:
                if agent is None:
                    raise ValueError("missing Secret Traitor agent")
                target_id = await agent.choose_murder_victim_async(
                    allowed_target_ids=remaining,
                    prior_proposals=[
                        {"proposer_id": secret.id, "target_id": pid} for pid in shortlist
                    ],
                )
                nomination["target_id"] = target_id
                if target_id is not None:
                    nomination["status"] = "valid" if target_id in remaining else "invalid"
            except Exception:
                nomination["status"] = "error"
            finally:
                if agent is not None:
                    agent.tool_context.pop("allowed_murder_target_ids", None)
                    agent.tool_context.pop("prior_murder_proposals", None)
            shortlist.append(
                nomination["target_id"]
                if nomination["status"] == "valid"
                else self._highest_threat_target(remaining)
            )
            decision["shortlist_nominations"].append(nomination)
        decision["shortlist_ids"] = sorted(shortlist)

        if not shortlist:
            state.murder_decision_history.append(decision)
            state.clear_pending_murder_reveal()
            shield_resolution = state.resolve_shields_for_murder_cycle(
                state.day, None, no_attempt_reason="cycle_completed_no_eligible_target"
            )
            if shield_resolution:
                decision["shield_resolution"] = shield_resolution
            return

        allowed = sorted(shortlist)
        for traitor in regulars:
            proposal = {"proposer_id": traitor.id, "target_id": None, "reasoning": "", "status": "missing"}
            regular_agent = self.player_agents.get(traitor.id)
            try:
                if regular_agent is None:
                    raise ValueError("missing proposer agent")
                target_id = await regular_agent.choose_murder_victim_async(
                    allowed_target_ids=list(allowed),
                    prior_proposals=list(decision["proposals"]),
                )
                proposal["target_id"] = target_id
                proposal["reasoning"] = getattr(regular_agent, "last_murder_reasoning", "")
                if target_id is not None:
                    proposal["status"] = "valid" if target_id in allowed else "invalid"
            except Exception:
                proposal["status"] = "error"
            finally:
                if regular_agent is not None:
                    regular_agent.tool_context.pop("allowed_murder_target_ids", None)
                    regular_agent.tool_context.pop("prior_murder_proposals", None)
            decision["proposals"].append(proposal)

        counts = Counter(p["target_id"] for p in decision["proposals"] if p["status"] == "valid")
        leaders = (
            sorted(pid for pid, n in counts.items() if n == max(counts.values()))
            if counts
            else []
        )
        if len(leaders) == 1:
            victim_id = leaders[0]
            decision["resolution_method"] = "proposal_count"
        elif leaders:
            victim_id = self._highest_threat_target(leaders)
            decision["resolution_method"] = "proposal_count_then_social_influence_then_player_id"
        else:
            victim_id = self._highest_threat_target(allowed)
            decision["resolution_method"] = "all_invalid_fallback_social_influence_then_player_id"
        decision["selected_target_id"] = victim_id
        state.murder_decision_history.append(decision)
        victim = state.get_player(victim_id)
        if victim is None or not victim.alive or victim.role is not Role.FAITHFUL or victim_id not in allowed:
            raise RuntimeError("Shortlist murder target is not a shortlisted living Faithful")

        protecting_grant = state.active_shield_grant_for(victim.id, state.day)
        shield_resolution = state.resolve_shields_for_murder_cycle(state.day, victim.id)
        if shield_resolution:
            decision["shield_resolution"] = shield_resolution
        if protecting_grant is not None:
            state.clear_pending_murder_reveal()
            state.add_event(
                "SHIELD_PROTECTED",
                "turret",
                data={"visibility": "public_safe"},
                narrative="A Shield prevented the murder attempt.",
            )
            return
        victim.alive = False
        state.murdered_players.append(victim.name)
        state.set_pending_murder_reveal(victim.id)

    async def _choose_duel_recruit_async(
        self,
        directive: RecruitmentDirective,
        pleaders: Tuple[Player, Player],
        mode: RecruitmentMode = RecruitmentMode.DUEL,
    ) -> Tuple[Player, Player, Dict[str, Any]]:
        """Pair modes: the Traitors pick which candidate they recruit.

        UK Celebrity S2 duel (uk-celebrity-s02.yaml): two Traitors pick two
        Faithfuls to plead; one is recruited, the other is murdered. Inferred:
        each living Traitor proposes which pleader is murdered (the murder
        tool, limited to the two pleader IDs); most proposals wins, and a tie
        or no valid proposal falls back to highest social influence, then
        player ID. The other pleader receives the private offer. Pleas are not
        modelled.

        US New Blood accomplice trial (us-s05-new-blood.yaml): two Accomplices
        do tests, then the original Traitors decide who joins the turret; the
        other is murdered. Same choice, but only living original (never
        recruited) Traitors propose; if none is alive, every living Traitor
        does (inferred). The tests are not modelled.
        """
        pleader_ids = [pleaders[0].id, pleaders[1].id]
        traitors = sorted(self.game_state.alive_traitors, key=lambda p: p.id)
        if mode is RecruitmentMode.ACCOMPLICE_TRIAL:
            traitors = [p for p in traitors if not p.was_recruited] or traitors
        key = "pleader_ids" if mode is RecruitmentMode.DUEL else "candidate_ids"
        record: Dict[str, Any] = {
            "day": self.game_state.day,
            "mode": mode.value,
            key: list(pleader_ids),
            "living_traitor_proposer_ids": [p.id for p in traitors],
            "proposals": [],
            "eligible_target_ids": list(pleader_ids),
            "recruit_target_id": None,
            "selected_target_id": None,
            "resolution_method": None,
            "resolution_status": None,
        }
        for traitor in traitors:
            proposal = {
                "proposer_id": traitor.id,
                "target_id": None,
                "reasoning": "",
                "status": "missing",
            }
            agent = self.player_agents.get(traitor.id)
            try:
                if agent is None:
                    raise ValueError("missing proposer agent")
                target_id = await agent.choose_murder_victim_async(
                    allowed_target_ids=list(pleader_ids),
                    prior_proposals=list(record["proposals"]),
                )
                proposal["target_id"] = target_id
                proposal["reasoning"] = getattr(agent, "last_murder_reasoning", "")
                if target_id is not None:
                    proposal["status"] = "valid" if target_id in pleader_ids else "invalid"
            except Exception:
                proposal["status"] = "error"
            finally:
                if agent is not None:
                    agent.tool_context.pop("allowed_murder_target_ids", None)
                    agent.tool_context.pop("prior_murder_proposals", None)
            record["proposals"].append(proposal)

        counts = Counter(
            p["target_id"] for p in record["proposals"] if p["status"] == "valid"
        )
        if counts:
            top = max(counts.values())
            leaders = sorted(pid for pid, count in counts.items() if count == top)
        else:
            leaders = []
        if len(leaders) == 1:
            reject_id = leaders[0]
            record["resolution_method"] = "proposal_count"
        else:
            reject_id = self._highest_threat_target(leaders or pleader_ids)
            record["resolution_method"] = (
                "proposal_count_then_social_influence_then_player_id"
                if leaders
                else "all_invalid_fallback_social_influence_then_player_id"
            )
        recruit_id = next(pid for pid in pleader_ids if pid != reject_id)
        record["recruit_target_id"] = recruit_id
        record["selected_target_id"] = reject_id
        recruit = self.game_state.get_player(recruit_id)
        reject = self.game_state.get_player(reject_id)
        assert recruit is not None and reject is not None
        return recruit, reject, record

    def _resolve_duel_reject_murder(
        self, reject: Player, record: Dict[str, Any]
    ) -> None:
        """Murder the rejected candidate once; Shields resolve as for any murder."""
        if not reject.alive or reject.role is not Role.FAITHFUL:
            raise RuntimeError("Pair-mode reject must be a living Faithful")
        before = len(self.game_state.murder_decision_history)
        self.game_state.murder_decision_history.append(record)
        protecting_grant = self.game_state.active_shield_grant_for(
            reject.id, self.game_state.day
        )
        shield_resolution = self.game_state.resolve_shields_for_murder_cycle(
            self.game_state.day, reject.id
        )
        if shield_resolution:
            record["shield_resolution"] = shield_resolution
        if protecting_grant is not None:
            record["resolution_status"] = "shield_protected"
            self.game_state.clear_pending_murder_reveal()
            self.game_state.add_event(
                "SHIELD_PROTECTED",
                "turret",
                data={"visibility": "public_safe"},
                narrative="A Shield prevented the murder attempt.",
            )
        else:
            record["resolution_status"] = "murdered"
            reject.alive = False
            self.game_state.murdered_players.append(reject.name)
            self.game_state.set_pending_murder_reveal(reject.id)
        if len(self.game_state.murder_decision_history) != before + 1:
            raise RuntimeError("Duel murder did not resolve once")

    async def _run_early_recruit_murder_async(self, recruit: Player) -> None:
        """IE S2 night one: originals shortlist, the new recruit alone picks.

        Sourced (ie-s02.yaml): the original Traitors shortlist (three names in
        S2) and the recruit, who does not attend the first conclave, solely
        chooses the murder from that shortlist. Inferred: one distinct
        nomination per living original Traitor; a missing/invalid nomination
        or recruit choice falls back to highest social influence then player
        ID. The recruit is handed only the shortlist IDs, never who proposed
        them. Shields resolve exactly as for an ordinary murder.
        """
        if (
            self.game_state.no_murder_final_transition.active
            or self.game_state.finale.status is not FinaleStatus.NOT_STARTED
        ):
            raise RuntimeError("Early-recruit murder is unavailable after final transition")
        originals = sorted(
            (p for p in self.game_state.alive_traitors if p.id != recruit.id),
            key=lambda player: player.id,
        )
        eligible_target_ids = sorted(
            p.id for p in self.game_state.alive_players if p.role == Role.FAITHFUL
        )
        decision: Dict[str, Any] = {
            "day": self.game_state.day,
            "living_traitor_proposer_ids": [p.id for p in originals],
            "proposals": [],
            "eligible_target_ids": eligible_target_ids,
            "shortlist_ids": [],
            "chooser_id": recruit.id,
            "chooser_choice": {"target_id": None, "reasoning": "", "status": "missing"},
            "selected_target_id": None,
            "resolution_method": "no_eligible_targets",
        }

        shortlist: List[str] = []
        for proposer in originals:
            remaining = [pid for pid in eligible_target_ids if pid not in shortlist]
            if not remaining:
                break
            proposal = {
                "proposer_id": proposer.id,
                "target_id": None,
                "reasoning": "",
                "status": "missing",
            }
            agent = self.player_agents.get(proposer.id)
            try:
                if agent is None:
                    raise ValueError("missing proposer agent")
                target_id = await agent.choose_murder_victim_async(
                    allowed_target_ids=remaining,
                    prior_proposals=list(decision["proposals"]),
                )
                proposal["target_id"] = target_id
                proposal["reasoning"] = getattr(agent, "last_murder_reasoning", "")
                if target_id is not None:
                    proposal["status"] = "valid" if target_id in remaining else "invalid"
            except Exception:
                proposal["status"] = "error"
            finally:
                if agent is not None:
                    agent.tool_context.pop("allowed_murder_target_ids", None)
                    agent.tool_context.pop("prior_murder_proposals", None)
            nominee = (
                proposal["target_id"]
                if proposal["status"] == "valid"
                else self._highest_threat_target(remaining)
            )
            shortlist.append(nominee)
            decision["proposals"].append(proposal)
        decision["shortlist_ids"] = list(shortlist)

        if not shortlist:
            self.game_state.murder_decision_history.append(decision)
            self.game_state.clear_pending_murder_reveal()
            shield_resolution = self.game_state.resolve_shields_for_murder_cycle(
                self.game_state.day,
                None,
                no_attempt_reason="cycle_completed_no_eligible_target",
            )
            if shield_resolution:
                decision["shield_resolution"] = shield_resolution
            return

        allowed = sorted(shortlist)
        choice = decision["chooser_choice"]
        agent = self.player_agents.get(recruit.id)
        try:
            if agent is None:
                raise ValueError("missing recruit agent")
            target_id = await agent.choose_murder_victim_async(
                allowed_target_ids=allowed, prior_proposals=[]
            )
            choice["target_id"] = target_id
            choice["reasoning"] = getattr(agent, "last_murder_reasoning", "")
            if target_id is not None:
                choice["status"] = "valid" if target_id in allowed else "invalid"
        except Exception:
            choice["status"] = "error"
        finally:
            if agent is not None:
                agent.tool_context.pop("allowed_murder_target_ids", None)
                agent.tool_context.pop("prior_murder_proposals", None)
        if choice["status"] == "valid":
            victim_id = choice["target_id"]
            decision["resolution_method"] = "early_recruit_choice_from_shortlist"
        else:
            victim_id = self._highest_threat_target(allowed)
            decision["resolution_method"] = (
                "early_recruit_invalid_fallback_social_influence_then_player_id"
            )
        decision["selected_target_id"] = victim_id
        self.game_state.murder_decision_history.append(decision)
        victim = self.game_state.get_player(victim_id)
        if victim is None or not victim.alive or victim.role is not Role.FAITHFUL:
            raise RuntimeError("Early-recruit murder target is not a living Faithful")

        protecting_grant = self.game_state.active_shield_grant_for(
            victim.id, self.game_state.day
        )
        shield_resolution = self.game_state.resolve_shields_for_murder_cycle(
            self.game_state.day, victim.id
        )
        if shield_resolution:
            decision["shield_resolution"] = shield_resolution
        if protecting_grant is not None:
            self.game_state.clear_pending_murder_reveal()
            self.game_state.add_event(
                "SHIELD_PROTECTED",
                "turret",
                data={"visibility": "public_safe"},
                narrative="A Shield prevented the murder attempt.",
            )
            return
        victim.alive = False
        self.game_state.murdered_players.append(victim.name)
        self.game_state.set_pending_murder_reveal(victim.id)

    def _player_name(self, player_id: str) -> str:
        player = self.game_state.get_player(player_id)
        return player.name if player is not None else player_id

    def _highest_threat_target(self, target_ids: List[str]) -> str:
        """Select highest social influence, then lexicographically smallest ID."""
        return min(
            target_ids,
            key=lambda target_id: (
                -self.game_state.get_player(target_id).stats.get(
                    "social_influence", 0.5
                ),
                target_id,
            ),
        )

    async def _create_death_list_async(self, faithful: List[Player]) -> List[str]:
        """Create Death List - pre-select 3-4 murder candidates.

        This mechanic restricts Traitor options when they've been "too efficient".

        Args:
            faithful: List of alive Faithfuls

        Returns:
            List of player IDs on the Death List
        """
        if len(faithful) == 0:
            return []

        # Typically 3-4 candidates
        num_candidates = min(random.randint(3, 4), len(faithful))

        # Simple selection: pick most threatening Faithfuls by social influence
        sorted_faithful = sorted(
            faithful, key=lambda p: p.stats.get("social_influence", 0.5), reverse=True
        )

        return [p.id for p in sorted_faithful[:num_candidates]]

    async def _collect_votes_parallel_async(
        self,
        allowed_targets: Optional[Set[str]] = None,
        *,
        round_type: Optional[str] = None,
        eligible_voter_ids: Optional[Set[str]] = None,
    ) -> Dict[str, str]:
        """Collect exactly one ballot per authoritative eligible living voter."""
        if round_type is None:
            round_type = "runoff" if allowed_targets is not None else "ordinary"
        if round_type not in {"ordinary", "runoff", "dagger"}:
            raise ValueError("ballot round_type must be ordinary, runoff or dagger")
        if round_type == "dagger" and (
            allowed_targets is None or not eligible_voter_ids
        ):
            raise ValueError("dagger ballot needs explicit targets and holder")
        alive_ids = sorted(player.id for player in self.game_state.alive_players)
        target_ids = (
            alive_ids
            if allowed_targets is None
            else sorted(set(alive_ids).intersection(allowed_targets))
        )
        if eligible_voter_ids is None:
            voter_ids = (
                alive_ids
                if round_type == "ordinary"
                else sorted(set(alive_ids).difference(target_ids))
            )
        else:
            voter_ids = sorted(set(alive_ids).intersection(eligible_voter_ids))
        fallback_explanation = (
            "No valid ballot explanation was provided; this fallback vote records "
            "a public choice from the eligible contestants."
        )

        async def vote_with_fallback(
            player_id: str,
        ) -> Optional[Tuple[str, str, str]]:
            agent = self.player_agents.get(player_id)
            per_voter_targets = sorted(
                target_id for target_id in target_ids if target_id != player_id
            )
            ballot_context = {
                "round_id": round_type,
                "stable_round_id": (
                    f"roundtable-day-{self.game_state.day}-{round_type}"
                ),
                "eligible": True,
                "allowed_target_ids": per_voter_targets,
            }
            try:
                if not per_voter_targets:
                    self.logger.warning(
                        f"No authoritative targets exist for eligible voter {player_id}; "
                        "omitting the ballot fail-closed."
                    )
                    return None
                if agent is None or agent.player is not self.game_state.get_player(
                    player_id
                ):
                    raise ValueError("missing or mismatched ballot agent")
                agent.tool_context.pop("vote_result", None)
                agent.tool_context.pop("ballot_action_invalid", None)
                agent.tool_context.pop(PUBLIC_INTERNALS_REJECTED, None)
                agent.tool_context.pop(PUBLIC_LENGTH_REJECTED, None)
                agent.tool_context["active_ballot_round"] = ballot_context
                target = await agent.cast_vote_async()
                vote_result = getattr(agent, "_last_vote_advisory", None)
                if not isinstance(vote_result, dict):
                    vote_result = agent.tool_context.get("vote_result", {})
                if (
                    target in per_voter_targets
                    and agent.tool_context.get("ballot_action_invalid") is not True
                ):
                    reasoning = vote_result.get("reasoning")
                    if (
                        vote_result.get("target") == target
                        and vote_result.get("round_id", round_type) == round_type
                        and isinstance(reasoning, str)
                        and reasoning.strip()
                        and len(reasoning.strip()) <= 500
                    ):
                        reasoning = reasoning.strip()
                        if self._public_text_issues(reasoning):
                            reasoning = self._sanitise_public(reasoning) or (
                                fallback_explanation
                            )
                        return player_id, target, reasoning[:500]
                    self.logger.info(
                        f"{player_id} did not supply a valid public explanation; "
                        "using a deterministic fallback ballot."
                    )
                if target:
                    self.logger.info(
                        f"{agent.player.name} selected outside tied candidates; "
                        "using an eligible fallback ballot."
                    )
            except Exception:
                self.logger.info(
                    f"Could not obtain a valid ballot for {player_id}; "
                    "using an eligible fallback ballot."
                )
            finally:
                if agent is not None:
                    agent.tool_context.pop("vote_result", None)
                    agent.tool_context.pop("active_ballot_round", None)
                    agent.tool_context.pop("ballot_action_invalid", None)
                    agent.tool_context.pop(PUBLIC_INTERNALS_REJECTED, None)
                    agent.tool_context.pop(PUBLIC_LENGTH_REJECTED, None)
                    if hasattr(agent, "_last_vote_advisory"):
                        delattr(agent, "_last_vote_advisory")
            if not per_voter_targets:
                return None
            return player_id, per_voter_targets[0], fallback_explanation

        vote_results = await asyncio.gather(
            *(vote_with_fallback(player_id) for player_id in voter_ids)
        )
        valid_vote_results = [result for result in vote_results if result is not None]
        self._latest_vote_explanations = {
            player_id: explanation
            for player_id, _target, explanation in valid_vote_results
        }
        votes = {
            player_id: target for player_id, target, _explanation in valid_vote_results
        }
        self._pending_ballot_rounds[round_type] = {
            "round_type": round_type,
            "eligible_voter_ids": voter_ids,
            "eligible_target_ids": target_ids,
            "votes": votes.copy(),
            "explanations": self._latest_vote_explanations.copy(),
        }
        return votes

    def _record_ballot_round(
        self,
        round_type: str,
        votes: Dict[str, str],
        *,
        initial_tied_ids: List[str],
        runoff_still_tied_ids: Optional[List[str]] = None,
        resolution: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Append one deterministic, JSON-safe, role-free ballot authority record."""
        pending = self._pending_ballot_rounds.get(round_type, {})
        alive_ids = sorted(player.id for player in self.game_state.alive_players)
        voter_ids = list(pending.get("eligible_voter_ids", sorted(votes)))
        target_ids = list(pending.get("eligible_target_ids", alive_ids))
        explanations = pending.get("explanations", self._latest_vote_explanations)
        tally = Counter(votes.values())
        public_entries: List[Dict[str, Any]] = []
        fallback = (
            "No valid ballot explanation was provided; this fallback vote records "
            "a public choice from the eligible contestants."
        )
        for sequence, (voter_id, target_id) in enumerate(sorted(votes.items()), 1):
            voter = self.game_state.get_player(voter_id)
            target = self.game_state.get_player(target_id)
            public_entries.append(
                {
                    "day": self.game_state.day,
                    "stable_round_id": (
                        f"roundtable-day-{self.game_state.day}-{round_type}"
                    ),
                    "round_id": round_type,
                    "round_type": round_type,
                    "sequence_index": sequence,
                    "voter_id": voter_id,
                    "voter_name": voter.name if voter else voter_id,
                    "target_id": target_id,
                    "target_name": target.name if target else target_id,
                    "explanation": str(explanations.get(voter_id, fallback))[:500],
                    "is_revote": round_type == "runoff",
                }
            )
        record = {
            "day": self.game_state.day,
            "stable_round_id": f"roundtable-day-{self.game_state.day}-{round_type}",
            "round_id": round_type,
            "round_type": round_type,
            "eligible_voter_ids": voter_ids,
            "eligible_target_ids": target_ids,
            "ballots": [
                {"voter_id": voter, "target_id": target}
                for voter, target in sorted(votes.items())
            ],
            "tally": {target: tally[target] for target in sorted(tally)},
            "public_explanations": public_entries,
            "initial_tied_ids": sorted(initial_tied_ids),
            "runoff_still_tied_ids": sorted(runoff_still_tied_ids or []),
            "resolution": dict(resolution or {}),
        }
        self.game_state.ballot_round_history.append(record)
        self.game_state.vote_explanation_history.extend(public_entries)
        return record

    def _publish_ballot_round(self, record: Dict[str, Any]) -> None:
        """Reveal one recorded role-free ballot round exactly once."""
        stable_round_id = record.get("stable_round_id")
        if not isinstance(stable_round_id, str):
            raise ValueError("recorded ballot round has no stable ID")
        matching_records = [
            item
            for item in self.game_state.ballot_round_history
            if item.get("stable_round_id") == stable_round_id
        ]
        if len(matching_records) != 1 or matching_records[0] is not record:
            raise ValueError(
                "ballot round must be uniquely recorded before publication"
            )
        if stable_round_id in self._published_ballot_round_ids:
            raise ValueError(f"ballot round already published: {stable_round_id}")

        published = copy.deepcopy(record)
        self._published_ballot_round_ids.add(stable_round_id)
        if published["round_type"] == "runoff":
            self.logger.info("Tied contestants did not vote in the runoff.")
        for entry in published["public_explanations"]:
            self.logger.info(
                f"  [{published['round_type']} #{entry['sequence_index']}] "
                f"{entry['voter_name']} voted for {entry['target_name']}: "
                f"{entry['explanation']}"
            )

        current_public_rounds = [
            copy.deepcopy(item)
            for item in self.game_state.ballot_round_history
            if item["day"] == self.game_state.day
            and item["stable_round_id"] in self._published_ballot_round_ids
        ]
        for agent in self.player_agents.values():
            if agent.player.alive:
                agent.tool_context["public_ballot_rounds"] = copy.deepcopy(
                    current_public_rounds
                )
        self._emit_event(
            EventType.BALLOT_ROUND_PUBLISHED,
            {"ballot_round": published},
        )

    def _record_public_vote_explanations(
        self, final_votes: Dict[str, str], is_revote: bool
    ) -> List[Dict[str, Any]]:
        """Store the final ballot reveal without changing legacy vote_history."""
        entries: List[Dict[str, Any]] = []
        fallback_explanation = (
            "No valid ballot explanation was provided; this fallback vote records "
            "a public choice from the eligible contestants."
        )
        for sequence_index, (voter_id, target_id) in enumerate(
            sorted(final_votes.items()), start=1
        ):
            voter = self.game_state.get_player(voter_id)
            target = self.game_state.get_player(target_id)
            if voter is None or target is None:
                continue
            explanation = self._latest_vote_explanations.get(
                voter_id, fallback_explanation
            )
            if not isinstance(explanation, str) or not explanation.strip():
                explanation = fallback_explanation
            entries.append(
                {
                    "day": self.game_state.day,
                    "sequence_index": sequence_index,
                    "voter_id": voter.id,
                    "voter_name": voter.name,
                    "target_id": target.id,
                    "target_name": target.name,
                    "explanation": explanation.strip()[:500],
                    "is_revote": bool(is_revote),
                }
            )
        self.game_state.vote_explanation_history.extend(entries)
        return entries

    async def _resolve_vote_tie_async(
        self, vote_counts: Counter, initial_votes: Dict[str, str]
    ) -> Tuple[str, Dict[str, str], Dict]:
        """Resolve voting ties using UK/US style revote, then random fallback.

        Args:
            vote_counts: Counter of votes per player
            initial_votes: Original votes dict

        Returns:
            Tuple of (banished_id, final_votes, tie_info_dict)
        """
        if not vote_counts:
            raise ValueError("ordinary ballot must contain an authoritative tally")
        highest_count = max(vote_counts.values())
        tied_ids = sorted(
            player_id
            for player_id, count in vote_counts.items()
            if count == highest_count
        )

        tie_info: Dict = {
            "revote_triggered": False,
            "random_resolution": False,
            "tied_names": [],
            "initial_tied_ids": tied_ids,
            "runoff_still_tied_ids": [],
        }

        # No tie - return winner directly
        if len(tied_ids) == 1:
            tie_info["resolution_type"] = "unique_ordinary_leader"
            ordinary_record = self._record_ballot_round(
                "ordinary",
                initial_votes,
                initial_tied_ids=tied_ids,
                resolution=tie_info,
            )
            self._publish_ballot_round(ordinary_record)
            return tied_ids[0], initial_votes, tie_info

        # TIE DETECTED - Initiate revote among tied players
        tie_info["revote_triggered"] = True
        tied_names = [
            (
                self.game_state.get_player(pid).name
                if self.game_state.get_player(pid)
                else pid
            )
            for pid in tied_ids
        ]
        tie_info["tied_names"] = tied_names

        self.logger.info(
            f"⚖️  Tie detected: {', '.join(tied_names)} with {highest_count} votes each. "
            "Initiating a runoff restricted to those targets; tied contestants "
            "will not cast runoff ballots."
        )

        ordinary_record = self._record_ballot_round(
            "ordinary",
            initial_votes,
            initial_tied_ids=tied_ids,
            resolution=tie_info,
        )
        self._publish_ballot_round(ordinary_record)

        # Only alive non-tied contestants vote, only for initial tied targets.
        revote = await self._collect_votes_parallel_async(
            set(tied_ids), round_type="runoff"
        )
        revote_counts = Counter(revote.values())
        if revote_counts:
            highest_revote = max(revote_counts.values())
            still_tied_ids = sorted(
                player_id
                for player_id, count in revote_counts.items()
                if count == highest_revote
            )
        else:
            still_tied_ids = tied_ids.copy()
        tie_info["runoff_still_tied_ids"] = still_tied_ids

        if (
            len(still_tied_ids) > 1
            and self._active_ruleset().tie_second == "dagger_chest"
        ):
            return await self._resolve_dagger_chest_tie_async(
                initial_votes, revote, tied_ids, still_tied_ids, tie_info
            )

        # Check if tie persists after revote
        if len(still_tied_ids) > 1:
            tie_info["random_resolution"] = True
            draw = self._deterministic_tie_draw(initial_votes, revote, still_tied_ids)
            tie_info["draw"] = draw
            tie_info["resolution_type"] = "deterministic_recorded_random_draw"
            banished_id = draw["selected_id"]
            still_tied_names = [
                (
                    self.game_state.get_player(pid).name
                    if self.game_state.get_player(pid)
                    else pid
                )
                for pid in still_tied_ids
            ]
            tie_info["tied_names"] = still_tied_names
            banished_name = (
                self.game_state.get_player(banished_id).name
                if self.game_state.get_player(banished_id)
                else banished_id
            )
            self.logger.info(
                f"⚖️  Tie persisted after revote between {', '.join(still_tied_names)}. "
                f"The recorded deterministic random draw selected {banished_name}."
            )
        else:
            banished_id = still_tied_ids[0]
            tie_info["resolution_type"] = "unique_runoff_leader"

        runoff_record = self._record_ballot_round(
            "runoff",
            revote,
            initial_tied_ids=tied_ids,
            runoff_still_tied_ids=still_tied_ids,
            resolution=tie_info,
        )
        self._publish_ballot_round(runoff_record)

        return banished_id, revote, tie_info

    async def _resolve_dagger_chest_tie_async(
        self,
        initial_votes: Dict[str, str],
        runoff_votes: Dict[str, str],
        initial_tied_ids: List[str],
        still_tied_ids: List[str],
        tie_info: Dict[str, Any],
    ) -> Tuple[str, Dict[str, str], Dict]:
        """IE second tie: a random non-tied player holds the dagger and decides.

        Sourced (ie-s02.yaml): after a tied runoff, one player chosen randomly
        from those not in the tie holds a dagger and decides (S2 skin: the
        non-tied players drew chests). Inferred: the holder pool is the runoff
        voters (alive, outside the original tie); the draw is the recorded
        SHA-256 draw; the holder casts one public ``dagger`` ballot restricted
        to the still-tied players, with the standard eligible fallback ballot.
        """
        holder_pool = sorted(
            player.id
            for player in self.game_state.alive_players
            if player.id not in set(initial_tied_ids)
        )
        tie_info["runoff_still_tied_ids"] = still_tied_ids
        tie_info["tied_names"] = [self._player_name(pid) for pid in still_tied_ids]
        if not holder_pool:
            # Inferred (ie_s2 ``banishment.tie_second:dagger_no_holder_fallback``):
            # an all-way tie leaves nobody outside the tie to hold the dagger,
            # so the recorded draw among the still-tied players decides, as
            # under ``random_among_tied``.
            tie_info["dagger_holder_pool"] = []
            tie_info["random_resolution"] = True
            draw = self._deterministic_tie_draw(
                initial_votes, runoff_votes, still_tied_ids
            )
            tie_info["draw"] = draw
            tie_info["resolution_type"] = "deterministic_recorded_random_draw"
            runoff_record = self._record_ballot_round(
                "runoff",
                runoff_votes,
                initial_tied_ids=initial_tied_ids,
                runoff_still_tied_ids=still_tied_ids,
                resolution=tie_info,
            )
            self._publish_ballot_round(runoff_record)
            self.logger.info(
                f"⚖️  Tie persisted between {', '.join(tie_info['tied_names'])} with "
                "no player outside the tie to hold the dagger. The recorded "
                f"deterministic random draw selected {self._player_name(draw['selected_id'])}."
            )
            return draw["selected_id"], runoff_votes, tie_info
        draw = self._deterministic_dagger_holder_draw(
            initial_votes, runoff_votes, still_tied_ids, holder_pool
        )
        holder_id = draw["selected_id"]
        tie_info["draw"] = draw
        tie_info["resolution_type"] = "dagger_chest_holder_decides"
        runoff_record = self._record_ballot_round(
            "runoff",
            runoff_votes,
            initial_tied_ids=initial_tied_ids,
            runoff_still_tied_ids=still_tied_ids,
            resolution=tie_info,
        )
        self._publish_ballot_round(runoff_record)

        self.logger.info(
            f"🗡️  Tie persisted between {', '.join(tie_info['tied_names'])}. "
            f"{self._player_name(holder_id)} drew the dagger and decides."
        )
        dagger_votes = await self._collect_votes_parallel_async(
            set(still_tied_ids), round_type="dagger", eligible_voter_ids={holder_id}
        )
        banished_id = dagger_votes.get(holder_id)
        if set(dagger_votes) != {holder_id} or banished_id not in still_tied_ids:
            raise RuntimeError("dagger decision must name one still-tied player")
        dagger_record = self._record_ballot_round(
            "dagger",
            dagger_votes,
            initial_tied_ids=initial_tied_ids,
            runoff_still_tied_ids=still_tied_ids,
            resolution=tie_info,
        )
        self._publish_ballot_round(dagger_record)
        return banished_id, runoff_votes, tie_info

    def _deterministic_dagger_holder_draw(
        self,
        initial_votes: Dict[str, str],
        runoff_votes: Dict[str, str],
        still_tied_ids: List[str],
        holder_pool: List[str],
    ) -> Dict[str, Any]:
        """Reproducible SHA-256 draw of the dagger holder from non-tied players."""
        identity = self._active_ruleset().identity
        candidates = sorted(holder_pool)
        canonical = {
            "purpose": "dagger_chest_holder",
            "ruleset_id": identity["id"],
            "ruleset_version": identity["version"],
            "day": self.game_state.day,
            "initial_ballots": sorted(initial_votes.items()),
            "runoff_ballots": sorted(runoff_votes.items()),
            "still_tied_ids": sorted(still_tied_ids),
            "holder_pool": candidates,
        }
        encoded = json.dumps(
            canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        selected_index = int(digest, 16) % len(candidates)
        return {
            "algorithm": "sha256-modulo-index-v1",
            "digest": digest,
            "candidate_order": candidates,
            "selected_index": selected_index,
            "selected_id": candidates[selected_index],
        }

    def _deterministic_tie_draw(
        self,
        initial_votes: Dict[str, str],
        runoff_votes: Dict[str, str],
        still_tied_ids: List[str],
    ) -> Dict[str, Any]:
        """Resolve a true second deadlock with reproducible SHA-256 evidence."""
        identity = self._active_ruleset().identity
        candidates = sorted(still_tied_ids)
        canonical = {
            "ruleset_id": identity["id"],
            "ruleset_version": identity["version"],
            "day": self.game_state.day,
            "initial_ballots": sorted(initial_votes.items()),
            "runoff_ballots": sorted(runoff_votes.items()),
            "still_tied_ids": candidates,
        }
        encoded = json.dumps(
            canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        selected_index = int(digest, 16) % len(candidates)
        return {
            "algorithm": "sha256-modulo-index-v1",
            "digest": digest,
            "candidate_order": candidates,
            "selected_index": selected_index,
            "selected_id": candidates[selected_index],
        }

    async def _parallel_reflection_async(self, events: List[str]) -> None:
        """Have all alive agents reflect on events in parallel.

        Args:
            events: List of event descriptions
        """
        alive_agents = [
            agent for agent in self.player_agents.values() if agent.player.alive
        ]

        # Create reflection tasks
        reflection_tasks = [
            agent.reflect_on_day_async(events) for agent in alive_agents
        ]

        # Execute in parallel
        await asyncio.gather(*reflection_tasks, return_exceptions=True)

    def _emergency_vote(
        self, player_id: str, allowed_targets: Optional[Set[str]] = None
    ) -> str:
        """Emergency fallback vote.

        Args:
            player_id: ID of voting player
            allowed_targets: Optional set of valid target IDs (for revotes)

        Returns:
            Random valid target
        """
        valid_targets = [
            p.id
            for p in self.game_state.alive_players
            if p.id != player_id
            and (allowed_targets is None or p.id in allowed_targets)
        ]
        return random.choice(valid_targets) if valid_targets else player_id

    def _clear_finale_contexts(self) -> None:
        """Erase every ephemeral finale action/publication key on every path."""
        self.game_state.finale.active_action_authority = None
        for agent in self.player_agents.values():
            for key in (
                "active_finale_action",
                "finale_action_result",
                "finale_action_invalid",
                "public_finale_rounds",
            ):
                agent.tool_context.pop(key, None)

    def _set_finale_action_authority(
        self,
        *,
        kind: FinaleActionKind,
        round_number: int,
        subround: FinaleActionSubround,
        voter_id: str,
        allowed_options: tuple[str, ...] = (),
        allowed_target_ids: tuple[str, ...] = (),
    ) -> FinaleActionAuthority:
        """Install the sole host capability for the immediately following request."""
        finale = self.game_state.finale
        if finale.active_action_authority is not None:
            raise RuntimeError("A finale action is already active")
        authority = FinaleActionAuthority(
            action_id=FinaleActionAuthority.stable_id(
                self.game_state.day, round_number, kind, subround, voter_id
            ),
            kind=kind,
            day=self.game_state.day,
            finale_round=round_number,
            subround=subround,
            eligible_voter_id=voter_id,
            allowed_options=allowed_options,
            allowed_target_ids=allowed_target_ids,
        )
        finale.active_action_authority = authority
        return authority

    def _finale_fallback_target(self, voter_id: str, allowed: List[str]) -> str:
        """Highest current suspicion, then stable ID; never role-conditioned."""
        return min(
            allowed,
            key=lambda target_id: (
                -(
                    self.game_state.trust_matrix.get_suspicion(voter_id, target_id)
                    if self.game_state.trust_matrix is not None
                    else 0.5
                ),
                target_id,
            ),
        )

    @staticmethod
    def _valid_finale_explanation(value: Any) -> bool:
        return (
            isinstance(value, str) and bool(value.strip()) and len(value.strip()) <= 500
        )

    async def _request_finale_decision(
        self, player: Player, round_number: int
    ) -> Dict[str, Any]:
        fallback = {
            "decision": "banish",
            "explanation": "No valid decision was submitted; the deterministic fallback is banish.",
        }
        agent = self.player_agents.get(player.id)
        candidate: Any = None
        try:
            if agent is None or agent.player is not player:
                raise ValueError("missing or mismatched finale agent")
            agent.tool_context.pop("finale_action_result", None)
            agent.tool_context.pop("finale_action_invalid", None)
            authority = self._set_finale_action_authority(
                kind=FinaleActionKind.DECISION,
                round_number=round_number,
                subround=FinaleActionSubround.DECISION,
                voter_id=player.id,
                allowed_options=("end", "banish"),
            )
            agent.tool_context["active_finale_action"] = authority.to_context_dict()
            candidate = await agent.decide_finale_end_banish_async(
                round_number, ["end", "banish"]
            )
            if candidate is None:
                candidate = agent.tool_context.get("finale_action_result")
            if (
                not isinstance(candidate, dict)
                or candidate.get("decision") not in {"end", "banish"}
                or not self._valid_finale_explanation(candidate.get("explanation"))
                or agent.tool_context.get("finale_action_invalid") is True
            ):
                candidate = fallback
        except Exception:
            candidate = fallback
        finally:
            self.game_state.finale.active_action_authority = None
            if agent is not None:
                agent.tool_context.pop("active_finale_action", None)
                agent.tool_context.pop("finale_action_result", None)
                agent.tool_context.pop("finale_action_invalid", None)
        return {
            "voter_id": player.id,
            "voter_name": player.name,
            "decision": candidate["decision"],
            "explanation": candidate["explanation"].strip(),
        }

    async def _collect_finale_ballot(
        self,
        round_number: int,
        subround: str,
        voter_ids: List[str],
        target_ids: List[str],
    ) -> Dict[str, Any]:
        """Collect, validate, and construct one public role-free ballot record."""
        ballots: List[Dict[str, Any]] = []
        published = copy.deepcopy(self.game_state.finale.banishment_rounds)
        for voter_id in sorted(voter_ids):
            player = self.game_state.get_player(voter_id)
            allowed = sorted(target for target in target_ids if target != voter_id)
            if player is None or not player.alive or not allowed:
                continue
            fallback_target = self._finale_fallback_target(voter_id, allowed)
            fallback = {
                "target_player_id": fallback_target,
                "explanation": (
                    "No valid ballot was submitted; the deterministic suspicion-then-ID "
                    "fallback selected this contestant."
                ),
            }
            agent = self.player_agents.get(voter_id)
            candidate: Any = None
            try:
                if agent is None or agent.player is not player:
                    raise ValueError("missing or mismatched finale agent")
                agent.tool_context["public_finale_rounds"] = copy.deepcopy(published)
                agent.tool_context.pop("finale_action_result", None)
                agent.tool_context.pop("finale_action_invalid", None)
                authority = self._set_finale_action_authority(
                    kind=FinaleActionKind.BANISHMENT,
                    round_number=round_number,
                    subround=FinaleActionSubround(subround),
                    voter_id=voter_id,
                    allowed_target_ids=tuple(allowed),
                )
                agent.tool_context["active_finale_action"] = authority.to_context_dict()
                candidate = await agent.cast_finale_banishment_vote_async(
                    round_number, subround, allowed, copy.deepcopy(published)
                )
                if candidate is None:
                    candidate = agent.tool_context.get("finale_action_result")
                if (
                    not isinstance(candidate, dict)
                    or candidate.get("target_player_id") not in allowed
                    or not self._valid_finale_explanation(candidate.get("explanation"))
                    or agent.tool_context.get("finale_action_invalid") is True
                ):
                    candidate = fallback
            except Exception:
                candidate = fallback
            finally:
                self.game_state.finale.active_action_authority = None
                if agent is not None:
                    for key in (
                        "active_finale_action",
                        "finale_action_result",
                        "finale_action_invalid",
                        "public_finale_rounds",
                    ):
                        agent.tool_context.pop(key, None)
            target = self.game_state.get_player(candidate["target_player_id"])
            ballots.append(
                {
                    "sequence_index": len(ballots) + 1,
                    "voter_id": voter_id,
                    "voter_name": player.name,
                    "target_id": candidate["target_player_id"],
                    "target_name": (
                        target.name if target else candidate["target_player_id"]
                    ),
                    "explanation": candidate["explanation"].strip(),
                }
            )
        tally = Counter(ballot["target_id"] for ballot in ballots)
        highest = max(tally.values()) if tally else 0
        leaders = sorted(target for target, count in tally.items() if count == highest)
        return {
            "day": self.game_state.day,
            "finale_round": round_number,
            "subround": subround,
            "stable_round_id": f"finale-day-{self.game_state.day}-round-{round_number}-{subround}",
            "eligible_voter_ids": sorted(voter_ids),
            "eligible_target_ids": sorted(target_ids),
            "ballots": ballots,
            "tally": {target: tally[target] for target in sorted(tally)},
            "highest_tied_ids": leaders,
            "draw": None,
        }

    def _ensure_finale_ballot_published(self, record: Dict[str, Any]) -> None:
        marker = record.get("publication_complete", False)
        if type(marker) is not bool:
            raise ValueError("Finale ballot publication marker must be boolean")
        if marker:
            return
        public_record = self._public_finale_record(record)
        if not self._publish_event_once(
            EventType.FINALE_BALLOT_ROUND_PUBLISHED,
            {"ballot_round": public_record},
        ):
            raise RuntimeError("Finale ballot publication failed before durability")
        record["publication_complete"] = True

    def _publish_finale_ballot(self, record: Dict[str, Any]) -> None:
        """Publish sequential ballots before runoff request or liveness mutation."""
        record["publication_complete"] = False
        self.game_state.finale.banishment_rounds.append(record)
        self.game_state.add_event(
            "FINALE_BALLOT_ROUND_PUBLISHED",
            GamePhase.FINAL_FIREPIT.value,
            data={"ballot_round": self._public_finale_record(record)},
            narrative="A final-firepit banishment ballot was published.",
        )
        self._ensure_finale_ballot_published(record)

    def _finale_draw(
        self,
        round_number: int,
        initial: Dict[str, Any],
        runoff: Dict[str, Any],
        candidates: List[str],
    ) -> Dict[str, Any]:
        ordered = sorted(candidates)
        canonical = json.dumps(
            {
                "day": self.game_state.day,
                "finale_round": round_number,
                "subround": "runoff",
                "candidate_order": ordered,
                "initial_ballots": [
                    [item["voter_id"], item["target_id"]] for item in initial["ballots"]
                ],
                "runoff_ballots": [
                    [item["voter_id"], item["target_id"]] for item in runoff["ballots"]
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        index = int(digest, 16) % len(ordered)
        return {
            "algorithm": "sha256",
            "canonical_input": canonical,
            "digest": digest,
            "candidate_order": ordered,
            "index": index,
            "selected_id": ordered[index],
        }

    def _ensure_finale_ended_published(self) -> Role:
        finale = self.game_state.finale
        finale_contract = self._active_ruleset().finale_contract
        minimum_roster = finale_contract["minimum_roster"]
        target_roster = finale_contract["target_roster"]
        winner = self._validate_ended_finale_resume(
            minimum_roster=minimum_roster,
            target_roster=target_roster,
        )
        # The game is decided: she is no longer concealed on FINALE_ENDED.
        self._end_secret_traitor_power_at_game_end()
        if finale.ended_emitted:
            return winner
        payload = {
            "terminal_condition": finale.terminal_condition,
            "winner": winner.value,
        }
        already = any(
            event.get("type") == "FINALE_ENDED"
            and (event.get("data") or {}).get("terminal_condition")
            == finale.terminal_condition
            for event in self.game_state.events
        )
        if not already:
            self.game_state.add_event(
                "FINALE_ENDED",
                GamePhase.FINAL_FIREPIT.value,
                data=payload,
                narrative="The final firepit ended under an authoritative condition.",
            )
        if not self._publish_event_once(EventType.FINALE_ENDED, payload):
            raise RuntimeError("FINALE_ENDED publication failed before durability")
        finale.ended_emitted = True
        return winner

    def _terminate_finale(self, condition: str) -> Role:
        if condition not in {"unanimous_end", "minimum_roster_reached"}:
            raise ValueError("Invalid authoritative finale terminal condition")
        finale = self.game_state.finale
        if finale.status is FinaleStatus.ENDED:
            if finale.terminal_condition != condition:
                raise ValueError("Ended finale terminal condition cannot change")
            return self._ensure_finale_ended_published()
        finale.status = FinaleStatus.ENDED
        finale.terminal_condition = condition
        finale.unresolved_reason = None
        finale.winner = (
            Role.TRAITOR if self.game_state.alive_traitors else Role.FAITHFUL
        )
        self.game_state.no_murder_final_transition.winner = finale.winner.value
        return self._ensure_finale_ended_published()

    def _require_uk_s3_terminal_policy_pack(
        self, finale_contract: Mapping[str, Any] | Dict[str, Any]
    ) -> TerminalPolicyPack:
        """Load and fail-closed-validate the ruleset-selected terminal policy pack."""
        pack_id = finale_contract.get("terminal_policy_pack_id")
        if not isinstance(pack_id, str) or not pack_id:
            raise ValueError("Finale terminal policy pack id is required")
        try:
            pack = get_admitted_terminal_policy_pack(pack_id)
        except TerminalPolicyError as error:
            raise ValueError(f"Unknown terminal policy pack: {pack_id!r}") from error
        try:
            pack.validate()
        except TerminalPolicyError as error:
            raise ValueError(f"Invalid terminal policy pack: {pack_id!r}") from error
        family = pack.family
        if (
            pack.pack_id != "uk_s3_vote_or_end"
            or family.family is not TerminalFamily.VOTE_OR_END
            or family.territory != "UK"
            or family.series != 3
            or family.validated is not True
        ):
            raise ValueError(
                "Finale requires the validated UK S3 vote-or-end terminal policy pack"
            )
        if pack.role_reveal.mode is not RoleRevealMode.NONE:
            raise ValueError(
                "UK S3 terminal policy requires terminal role reveal mode none"
            )
        if (
            pack.layout.layout_id is not LayoutId.SEATED_FIRE_CIRCLE
            or pack.layout.physical_capacity != 4
            or pack.layout.active_finalists != 4
            or pack.layout.settle_reflow_allowed is not True
            or pack.layout.preserve_unused_stations is not False
        ):
            raise ValueError(
                "UK S3 terminal policy layout must match seated_fire_circle final four"
            )
        if (
            pack.tie is None
            or pack.tie.kind
            is not TerminalTieKind.UK_TIED_TARGET_RUNOFF_THEN_DETERMINISTIC_DRAW
            or pack.tie.first_deadlock
            is not TerminalTieResolutionKind.RUNOFF_TIED_TARGETS
            or pack.tie.second_deadlock
            is not TerminalTieResolutionKind.DETERMINISTIC_DRAW
            or pack.tie.allow_random_loss is not False
            or pack.tie.us_microstates != ()
        ):
            raise ValueError(
                "UK S3 terminal policy must use runoff-then-deterministic-draw ties"
            )
        return pack

    @staticmethod
    def _map_finale_decisions_to_vote_or_end(
        decisions: List[Dict[str, Any]],
    ) -> Dict[str, VoteOrEndChoice]:
        """Map published end/banish vocabulary onto the pure vote-or-end choices."""
        mapped: Dict[str, VoteOrEndChoice] = {}
        for item in decisions:
            voter_id = item["voter_id"]
            raw = item["decision"]
            if raw == "end":
                mapped[voter_id] = VoteOrEndChoice.END_GAME
            elif raw == "banish":
                mapped[voter_id] = VoteOrEndChoice.BANISH_AGAIN
            else:
                raise ValueError(f"Unknown finale decision for {voter_id!r}: {raw!r}")
        return mapped

    def _authorize_uk_terminal_name_vote_deadlock(
        self,
        *,
        tie_policy: TerminalTiePolicy,
        deadlock_index: int,
        expected: TerminalTieResolutionKind,
    ) -> None:
        """Consume the pure tie-policy seam; fail closed if resolution is unauthorized."""
        step = resolve_terminal_tie_deadlock(
            policy=tie_policy, deadlock_index=deadlock_index
        )
        if step.allow_random_loss is not False:
            raise ValueError("Terminal tie policy cannot authorize random loss")
        if step.resolution is not expected:
            raise ValueError(
                f"UK terminal tie deadlock {deadlock_index} unauthorized: "
                f"{step.resolution.value}"
            )

    @staticmethod
    def _decision_round_is_unanimous_end(record: Mapping[str, Any]) -> bool:
        decisions = record.get("decisions") or []
        return bool(decisions) and all(
            isinstance(item, Mapping) and item.get("decision") == "end"
            for item in decisions
        )

    def _validate_restored_finale_decision_record(
        self, record: Mapping[str, Any], expected_voter_ids: List[str]
    ) -> None:
        if (
            record.get("eligible_voter_ids") != expected_voter_ids
            or record.get("allowed_options") != ["end", "banish"]
        ):
            raise ValueError("Malformed ACTIVE finale decision authority")
        decisions = record.get("decisions")
        if not isinstance(decisions, list) or len(decisions) != len(expected_voter_ids):
            raise ValueError("Malformed ACTIVE finale decision authority")
        seen: List[str] = []
        for item in decisions:
            if not isinstance(item, Mapping):
                raise ValueError("Malformed ACTIVE finale decision authority")
            voter_id = item.get("voter_id")
            player = self.game_state.get_player(voter_id) if isinstance(voter_id, str) else None
            if (
                player is None
                or voter_id not in expected_voter_ids
                or voter_id in seen
                or item.get("voter_name") != player.name
                or item.get("decision") not in {"end", "banish"}
                or not self._valid_finale_explanation(item.get("explanation"))
            ):
                raise ValueError("Malformed ACTIVE finale decision authority")
            seen.append(voter_id)
        if seen != expected_voter_ids:
            raise ValueError("Malformed ACTIVE finale decision authority")

    def _validate_restored_finale_ballot_record(
        self,
        record: Mapping[str, Any],
        *,
        expected_voter_ids: List[str],
        expected_target_ids: List[str],
    ) -> None:
        ballots = record.get("ballots")
        if (
            record.get("eligible_voter_ids") != expected_voter_ids
            or record.get("eligible_target_ids") != expected_target_ids
            or not isinstance(ballots, list)
            or len(ballots) != len(expected_voter_ids)
        ):
            raise ValueError("Malformed ACTIVE finale ballot authority")
        seen: List[str] = []
        tally: Counter[str] = Counter()
        for index, item in enumerate(ballots, start=1):
            if not isinstance(item, Mapping):
                raise ValueError("Malformed ACTIVE finale ballot authority")
            voter_id = item.get("voter_id")
            target_id = item.get("target_id")
            voter = self.game_state.get_player(voter_id) if isinstance(voter_id, str) else None
            target = self.game_state.get_player(target_id) if isinstance(target_id, str) else None
            if (
                voter is None
                or target is None
                or voter_id not in expected_voter_ids
                or voter_id in seen
                or target_id not in expected_target_ids
                or target_id == voter_id
                or item.get("sequence_index") != index
                or item.get("voter_name") != voter.name
                or item.get("target_name") != target.name
                or not self._valid_finale_explanation(item.get("explanation"))
            ):
                raise ValueError("Malformed ACTIVE finale ballot authority")
            seen.append(voter_id)
            tally[target_id] += 1
        if seen != expected_voter_ids:
            raise ValueError("Malformed ACTIVE finale ballot authority")
        expected_tally = {target: tally[target] for target in sorted(tally)}
        highest = max(tally.values()) if tally else 0
        expected_leaders = sorted(
            target for target, count in tally.items() if count == highest
        )
        if (
            record.get("tally") != expected_tally
            or record.get("highest_tied_ids") != expected_leaders
        ):
            raise ValueError("Malformed ACTIVE finale ballot authority")

    def _validate_active_finale_resume(
        self,
        *,
        minimum_roster: int,
        target_roster: int,
        allow_ended: bool = False,
    ) -> None:
        state = self.game_state
        finale = state.finale
        expected_status = FinaleStatus.ENDED if allow_ended else FinaleStatus.ACTIVE
        if finale.status is not expected_status:
            raise ValueError(
                f"Finale resume validation requires {expected_status.value.upper()} status"
            )
        living_ids = sorted(player.id for player in state.alive_players)
        initial = list(finale.initial_roster_ids)
        if (
            not finale.b6a_consumed
            or type(finale.started_emitted) is not bool
            or type(finale.b6a_consumed) is not bool
            or type(finale.ended_emitted) is not bool
            or (
                not finale.started_emitted
                and bool(
                    finale.decision_rounds
                    or finale.banishment_rounds
                    or finale.banished_player_ids
                )
            )
            or not isinstance(finale.entry_day, int)
            or finale.entry_day != state.day
            or (
                not allow_ended
                and state.phase is not GamePhase.FINAL_FIREPIT
            )
            or (
                allow_ended
                and state.phase not in {GamePhase.FINAL_FIREPIT, GamePhase.ENDED}
            )
            or sorted(initial) != initial
            or not initial
            or len(initial) != len(set(initial))
            or not (minimum_roster <= len(initial) <= target_roster)
            or (
                not allow_ended
                and (
                    finale.terminal_condition is not None
                    or finale.winner is not None
                    or finale.unresolved_reason is not None
                    or finale.ended_emitted
                )
            )
            or (
                allow_ended
                and (
                    finale.terminal_condition
                    not in {"unanimous_end", "minimum_roster_reached"}
                    or finale.winner is None
                    or finale.unresolved_reason is not None
                )
            )
            or type(finale.round_number) is not int
            or finale.round_number < 0
            or finale.round_number != len(finale.decision_rounds)
            or any(pid not in initial for pid in living_ids)
            or any(pid not in initial for pid in finale.banished_player_ids)
            or set(living_ids) | set(finale.banished_player_ids) != set(initial)
            or set(living_ids).intersection(finale.banished_player_ids)
            or set(finale.banished_true_roles) != set(finale.banished_player_ids)
            or len(finale.banished_emitted_ids) != len(
                set(finale.banished_emitted_ids)
            )
            or not set(finale.banished_emitted_ids).issubset(
                set(finale.banished_player_ids)
            )
            or any(
                not isinstance(role, str) or role not in {item.value for item in Role}
                for role in finale.banished_true_roles.values()
            )
        ):
            raise ValueError("Malformed or inconsistent ACTIVE finale resume state")

        for player_id, stored_role in finale.banished_true_roles.items():
            player = state.get_player(player_id)
            if player is None or stored_role != player.role.value:
                raise ValueError("Malformed banished role authority")

        # Decision / ballot stable IDs and round numbering must be mutual.
        seen_decision_rounds: set[int] = set()
        for index, record in enumerate(finale.decision_rounds, start=1):
            if not isinstance(record, Mapping):
                raise ValueError("Malformed ACTIVE finale resume state")
            rn = record.get("finale_round")
            stable = record.get("stable_round_id")
            if (
                type(rn) is not int
                or rn != index
                or record.get("day") != state.day
                or rn in seen_decision_rounds
                or stable != f"finale-day-{state.day}-round-{rn}-decision"
                or type(record.get("publication_complete", False)) is not bool
                or not isinstance(record.get("decisions"), list)
                or not record.get("decisions")
            ):
                raise ValueError("Malformed ACTIVE finale resume state")
            expected_voter_ids = sorted(
                set(initial).difference(finale.banished_player_ids[: index - 1])
            )
            self._validate_restored_finale_decision_record(
                record, expected_voter_ids
            )
            seen_decision_rounds.add(rn)

        non_end_rounds = {
            record["finale_round"]
            for record in finale.decision_rounds
            if not self._decision_round_is_unanimous_end(record)
        }
        for ballot in finale.banishment_rounds:
            ballot_round = ballot.get("finale_round") if isinstance(ballot, Mapping) else None
            if (
                not isinstance(ballot, Mapping)
                or type(ballot_round) is not int
                or ballot_round < 1
                or ballot_round > len(finale.decision_rounds)
                or ballot_round not in non_end_rounds
                or ballot.get("day") != state.day
                or type(ballot.get("publication_complete", False)) is not bool
                or ballot.get("subround") not in {"initial", "runoff"}
            ):
                raise ValueError("Malformed ACTIVE finale resume state")

        banished_index = 0
        for record in finale.decision_rounds:
            rn = int(record["finale_round"])
            ballots = [
                b
                for b in finale.banishment_rounds
                if isinstance(b, Mapping) and b.get("finale_round") == rn
            ]
            if self._decision_round_is_unanimous_end(record):
                if ballots or banished_index != len(finale.banished_player_ids):
                    raise ValueError("Malformed ACTIVE finale resume state")
                if record is not finale.decision_rounds[-1]:
                    raise ValueError("Malformed ACTIVE finale resume state")
                continue
            initials = [b for b in ballots if b.get("subround") == "initial"]
            runoffs = [b for b in ballots if b.get("subround") == "runoff"]
            if len(initials) > 1 or len(runoffs) > 1:
                raise ValueError("Malformed ACTIVE finale resume state")
            if not initials:
                if runoffs or banished_index != len(finale.banished_player_ids):
                    raise ValueError("Malformed ACTIVE finale resume state")
                if record is not finale.decision_rounds[-1]:
                    raise ValueError("Malformed ACTIVE finale resume state")
                continue
            initial = initials[0]
            if initial.get("stable_round_id") != (
                f"finale-day-{state.day}-round-{rn}-initial"
            ):
                raise ValueError("Malformed ACTIVE finale resume state")
            round_living_ids = sorted(
                set(finale.initial_roster_ids).difference(
                    finale.banished_player_ids[: rn - 1]
                )
            )
            self._validate_restored_finale_ballot_record(
                initial,
                expected_voter_ids=round_living_ids,
                expected_target_ids=round_living_ids,
            )
            if initial.get("draw") is not None:
                raise ValueError("Malformed ACTIVE finale resume state")
            leaders = initial.get("highest_tied_ids") or []
            if not isinstance(leaders, list) or not leaders:
                raise ValueError("Malformed ACTIVE finale resume state")
            if len(leaders) == 1:
                expected_id = leaders[0]
                if runoffs:
                    raise ValueError("Malformed ACTIVE finale resume state")
            else:
                if not runoffs:
                    if banished_index != len(finale.banished_player_ids):
                        raise ValueError("Malformed ACTIVE finale resume state")
                    if record is not finale.decision_rounds[-1]:
                        raise ValueError("Malformed ACTIVE finale resume state")
                    continue
                runoff = runoffs[0]
                if runoff.get("stable_round_id") != (
                    f"finale-day-{state.day}-round-{rn}-runoff"
                ):
                    raise ValueError("Malformed ACTIVE finale resume state")
                self._validate_restored_finale_ballot_record(
                    runoff,
                    expected_voter_ids=sorted(
                        set(round_living_ids).difference(leaders)
                    ),
                    expected_target_ids=sorted(leaders),
                )
                runoff_leaders = runoff.get("highest_tied_ids") or list(leaders)
                if len(runoff_leaders) == 1:
                    if runoff.get("draw") is not None:
                        raise ValueError("Malformed ACTIVE finale resume state")
                    expected_id = runoff_leaders[0]
                else:
                    draw = runoff.get("draw")
                    expected_draw = self._finale_draw(
                        rn, dict(initial), dict(runoff), list(runoff_leaders)
                    )
                    if not isinstance(draw, Mapping) or draw != expected_draw:
                        raise ValueError("Malformed ACTIVE finale resume state")
                    expected_id = draw.get("selected_id")
                    if not expected_id:
                        raise ValueError("Malformed ACTIVE finale resume state")
            if banished_index >= len(finale.banished_player_ids):
                if record is not finale.decision_rounds[-1]:
                    raise ValueError("Malformed ACTIVE finale resume state")
                continue
            if finale.banished_player_ids[banished_index] != expected_id:
                raise ValueError("Malformed ACTIVE finale resume state")
            banished_index += 1
        if banished_index != len(finale.banished_player_ids):
            raise ValueError("Malformed ACTIVE finale resume state")

        transition = state.no_murder_final_transition
        if transition.active:
            raise ValueError("Malformed ACTIVE finale resume state")

    def _validate_ended_finale_resume(
        self, *, minimum_roster: int, target_roster: int
    ) -> Role:
        self._validate_active_finale_resume(
            minimum_roster=minimum_roster,
            target_roster=target_roster,
            allow_ended=True,
        )
        finale = self.game_state.finale
        living = self.game_state.alive_players
        if (
            not finale.started_emitted
            or any(
                record.get("publication_complete") is not True
                for record in [*finale.decision_rounds, *finale.banishment_rounds]
            )
            or finale.banished_emitted_ids != finale.banished_player_ids
        ):
            raise ValueError("Malformed ENDED finale publication authority")

        if finale.terminal_condition == "unanimous_end":
            if (
                len(living) <= minimum_roster
                or not finale.decision_rounds
                or not self._decision_round_is_unanimous_end(
                    finale.decision_rounds[-1]
                )
            ):
                raise ValueError("Malformed ENDED finale terminal proof")
        elif finale.terminal_condition == "minimum_roster_reached":
            if len(living) != minimum_roster or (
                finale.decision_rounds
                and self._decision_round_is_unanimous_end(
                    finale.decision_rounds[-1]
                )
            ):
                raise ValueError("Malformed ENDED finale terminal proof")
        else:
            raise ValueError("Malformed ENDED finale terminal condition")

        winner = finale.winner
        if isinstance(winner, str):
            try:
                winner = Role(winner.lower())
            except ValueError as exc:
                raise ValueError("Ended finale is missing a valid winner") from exc
        expected_winner = (
            Role.TRAITOR if self.game_state.alive_traitors else Role.FAITHFUL
        )
        if winner is not expected_winner:
            raise ValueError("Ended finale winner conflicts with authoritative roster")
        return expected_winner

    def _emit_finale_started_once(self, roster: List[str]) -> None:
        finale = self.game_state.finale
        if finale.started_emitted:
            return
        already = any(event.get("type") == "FINALE_STARTED" for event in self.game_state.events)
        if not already:
            self.game_state.add_event(
                "FINALE_STARTED",
                GamePhase.FINAL_FIREPIT.value,
                data={"entry_day": self.game_state.day, "initial_roster_ids": roster},
                narrative="The final firepit began.",
            )
        if not self._publish_event_once(
            EventType.FINALE_STARTED,
            {"entry_day": self.game_state.day, "initial_roster_ids": roster},
        ):
            raise RuntimeError("FINALE_STARTED publication failed before durability")
        finale.started_emitted = True

    @staticmethod
    def _public_finale_record(record: Mapping[str, Any]) -> Dict[str, Any]:
        """Strip host-only publication microstate from a public round record."""
        return {
            key: copy.deepcopy(value)
            for key, value in record.items()
            if key != "publication_complete"
        }

    def _ensure_finale_decision_published(self, record: Dict[str, Any]) -> None:
        marker = record.get("publication_complete", False)
        if type(marker) is not bool:
            raise ValueError("Finale decision publication marker must be boolean")
        if marker:
            return
        public_record = self._public_finale_record(record)
        if not self._publish_event_once(
            EventType.FINALE_DECISION_ROUND_PUBLISHED,
            {"decision_round": public_record},
        ):
            raise RuntimeError("Finale decision publication failed before durability")
        record["publication_complete"] = True

    def _commit_finale_decision_round(
        self, number: int, living: List[Player], decisions: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        state = self.game_state
        decision_record = {
            "day": state.day,
            "finale_round": number,
            "stable_round_id": f"finale-day-{state.day}-round-{number}-decision",
            "eligible_voter_ids": [player.id for player in living],
            "allowed_options": ["end", "banish"],
            "decisions": decisions,
            "publication_complete": False,
        }
        # Mutation boundary: round_number + append only after full collection.
        state.finale.round_number = number
        state.finale.decision_rounds.append(decision_record)
        state.add_event(
            "FINALE_DECISION_ROUND_PUBLISHED",
            GamePhase.FINAL_FIREPIT.value,
            data={"decision_round": self._public_finale_record(decision_record)},
            narrative="The final-firepit End/Banish decisions were published.",
        )
        self._ensure_finale_decision_published(decision_record)
        return decision_record

    def _ensure_finalist_banishment_published(self, banished: Player) -> None:
        finale = self.game_state.finale
        if banished.id in finale.banished_emitted_ids:
            return
        payload = {
            "player_id": banished.id,
            "player_name": banished.name,
            "role_revealed": False,
        }
        if not self._publish_event_once(EventType.FINALIST_BANISHED, payload):
            raise RuntimeError("Finalist banishment publication failed before durability")
        finale.banished_emitted_ids.append(banished.id)

    def _apply_finale_banishment(self, banished_id: str) -> None:
        state = self.game_state
        banished = state.get_player(banished_id)
        if banished_id in state.finale.banished_player_ids:
            if banished is None or banished.alive:
                raise ValueError("Persisted finale banishment is inconsistent")
            self._ensure_finalist_banishment_published(banished)
            return
        if banished is None or not banished.alive:
            raise ValueError("Finale selected an ineligible banishment")
        banished.alive = False
        state.banished_players.append(banished.name)
        self._update_secret_traitor_power(include_schedule=False)
        state.finale.banished_player_ids.append(banished.id)
        state.finale.banished_true_roles[banished.id] = banished.role.value
        state.add_event(
            "FINALIST_BANISHED",
            GamePhase.FINAL_FIREPIT.value,
            target=banished.id,
            data={
                "player_id": banished.id,
                "player_name": banished.name,
                "role_revealed": False,
            },
            narrative=f"{banished.name} was banished without a role reveal.",
        )
        self._ensure_finalist_banishment_published(banished)

    async def _resolve_finale_banishment_for_round(
        self,
        *,
        number: int,
        living_ids: List[str],
        tie_policy: TerminalTiePolicy,
    ) -> None:
        """Resume-aware ballot → banishment for one non-ending decision round."""
        state = self.game_state
        existing = [
            b
            for b in state.finale.banishment_rounds
            if b.get("finale_round") == number
        ]
        initial_list = [b for b in existing if b.get("subround") == "initial"]
        runoff_list = [b for b in existing if b.get("subround") == "runoff"]

        if not initial_list:
            initial = await self._collect_finale_ballot(
                number, "initial", living_ids, living_ids
            )
            if not initial["highest_tied_ids"]:
                raise ValueError("Finale initial ballot produced no leader")
            self._publish_finale_ballot(initial)
        else:
            initial = initial_list[0]
            self._ensure_finale_ballot_published(initial)

        leaders = list(initial["highest_tied_ids"])
        if len(leaders) == 1:
            banished_id = leaders[0]
        else:
            if not runoff_list:
                self._authorize_uk_terminal_name_vote_deadlock(
                    tie_policy=tie_policy,
                    deadlock_index=1,
                    expected=TerminalTieResolutionKind.RUNOFF_TIED_TARGETS,
                )
                runoff_voters = sorted(set(living_ids).difference(leaders))
                runoff = await self._collect_finale_ballot(
                    number, "runoff", runoff_voters, leaders
                )
                runoff_leaders = runoff["highest_tied_ids"] or list(leaders)
                if len(runoff_leaders) != 1:
                    self._authorize_uk_terminal_name_vote_deadlock(
                        tie_policy=tie_policy,
                        deadlock_index=2,
                        expected=TerminalTieResolutionKind.DETERMINISTIC_DRAW,
                    )
                    draw = self._finale_draw(number, initial, runoff, runoff_leaders)
                    runoff["draw"] = draw
                self._publish_finale_ballot(runoff)
            else:
                runoff = runoff_list[0]
                self._ensure_finale_ballot_published(runoff)
            runoff_leaders = runoff.get("highest_tied_ids") or list(leaders)
            if len(runoff_leaders) == 1:
                banished_id = runoff_leaders[0]
            else:
                draw = runoff.get("draw")
                if not isinstance(draw, Mapping) or not draw.get("selected_id"):
                    # Published runoff without draw — complete draw now.
                    self._authorize_uk_terminal_name_vote_deadlock(
                        tie_policy=tie_policy,
                        deadlock_index=2,
                        expected=TerminalTieResolutionKind.DETERMINISTIC_DRAW,
                    )
                    draw = self._finale_draw(
                        number, initial, runoff, list(runoff_leaders)
                    )
                    runoff["draw"] = draw
                banished_id = draw["selected_id"]

        self._apply_finale_banishment(banished_id)

    async def _run_final_firepit_async(self) -> Role:
        """Consume B6a (or resume ACTIVE) and resolve the UK S3 finale."""
        state = self.game_state
        transition = state.no_murder_final_transition
        finale_contract = self._active_ruleset().finale_contract
        terminal_pack = self._require_uk_s3_terminal_policy_pack(finale_contract)
        tie_policy = terminal_pack.tie
        assert tie_policy is not None
        minimum_roster = finale_contract["minimum_roster"]
        target_roster = finale_contract["target_roster"]

        if state.finale.status is FinaleStatus.ENDED:
            return self._ensure_finale_ended_published()

        if state.finale.status is FinaleStatus.NOT_STARTED:
            roster = sorted(player.id for player in state.alive_players)
            if (
                not transition.active
                or state.phase is not GamePhase.FINAL_FIREPIT
                or not isinstance(transition.entry_day, int)
                or transition.entry_day != state.day
                or transition.surviving_roster_ids != roster
                or transition.observed_roster_ids != roster
                or transition.target_roster != target_roster
                or transition.target_match != (len(roster) == target_roster)
                or not isinstance(transition.transition_reason, str)
                or not transition.transition_reason
                or transition.winner is not None
                or not minimum_roster <= len(roster) <= target_roster
            ):
                raise ValueError("A valid active B6a final transition is required")

            state.finale = FinaleState(
                status=FinaleStatus.ACTIVE,
                entry_day=state.day,
                initial_roster_ids=roster,
                b6a_consumed=True,
                started_emitted=False,
            )
            transition.active = False
            self._emit_finale_started_once(roster)
        elif state.finale.status is FinaleStatus.ACTIVE:
            self._validate_active_finale_resume(
                minimum_roster=minimum_roster, target_roster=target_roster
            )
            for banished_id in state.finale.banished_player_ids:
                banished = state.get_player(banished_id)
                if banished is None:
                    raise ValueError("Persisted finale banishment references unknown player")
                self._ensure_finalist_banishment_published(banished)
            self._emit_finale_started_once(list(state.finale.initial_roster_ids))
        else:
            raise ValueError(
                f"Final-firepit cannot resume from status {state.finale.status!r}"
            )

        try:
            while state.finale.status is FinaleStatus.ACTIVE:
                living = sorted(state.alive_players, key=lambda player: player.id)
                if len(living) == minimum_roster:
                    return self._terminate_finale("minimum_roster_reached")
                if len(living) < minimum_roster or len(living) > target_roster:
                    raise ValueError(
                        "Finale living roster escaped authoritative bounds"
                    )

                # Resume incomplete unanimous-end terminate if needed.
                if state.finale.decision_rounds:
                    last = state.finale.decision_rounds[-1]
                    self._ensure_finale_decision_published(last)
                    if self._decision_round_is_unanimous_end(last):
                        return self._terminate_finale("unanimous_end")
                    rn = int(last["finale_round"])
                    banished_for_round = len(
                        [
                            pid
                            for pid in state.finale.banished_player_ids
                            # banished count should match completed non-end rounds
                        ]
                    )
                    completed_non_end = sum(
                        1
                        for record in state.finale.decision_rounds
                        if not self._decision_round_is_unanimous_end(record)
                    )
                    if banished_for_round < completed_non_end:
                        # Living ids for that historical round = initial - prior banished
                        prior = completed_non_end - 1
                        prior_banished = state.finale.banished_player_ids[:prior]
                        living_ids = sorted(
                            set(state.finale.initial_roster_ids).difference(
                                prior_banished
                            )
                        )
                        await self._resolve_finale_banishment_for_round(
                            number=rn,
                            living_ids=living_ids,
                            tie_policy=tie_policy,
                        )
                        continue

                # Fresh decision round: collect fully before any commit.
                number = len(state.finale.decision_rounds) + 1
                decisions = [
                    await self._request_finale_decision(player, number)
                    for player in living
                ]
                actor_ids = [player.id for player in living]
                policy_choices = self._map_finale_decisions_to_vote_or_end(decisions)
                vote_or_end = resolve_vote_or_end(
                    actor_ids=actor_ids,
                    choices=policy_choices,
                )
                self._commit_finale_decision_round(number, living, decisions)
                if vote_or_end.ends:
                    return self._terminate_finale("unanimous_end")

                living_ids = [player.id for player in living]
                await self._resolve_finale_banishment_for_round(
                    number=number,
                    living_ids=living_ids,
                    tie_policy=tie_policy,
                )
            raise ValueError("Finale exited without a valid terminal condition")
        finally:
            self._clear_finale_contexts()

    # Synchronous wrapper
    def run_game(self) -> str:
        """Synchronous wrapper for run_game_async."""
        return asyncio.run(self.run_game_async())

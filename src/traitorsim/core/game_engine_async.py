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
import os
import random
from typing import Any, List, Dict, Optional, Set, Tuple
from collections import Counter

from ..agents.player_agent_sdk import PlayerAgentSDK
from ..agents.game_master_interactions import GameMasterInteractions
from ..core.game_state import (
    GameState,
    Player,
    RecruitmentDirective,
    RecruitmentMode,
    RecruitmentStatus,
    Role,
    ShieldGrantRequest,
    ShieldVisibility,
)
from ..core.config import GameConfig
from ..core.enums import GamePhase
from ..core.rulesets import load_ruleset
from ..events import EventBus, EventType
from ..events.projection import build_projection_from_state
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
    ):
        """Initialize async game engine.

        Args:
            config: Game configuration (uses defaults if None)
            event_bus: Optional event sink for the projection API; when None
                and config.enable_event_log is set, one is created at game start
        """
        self.config = config or GameConfig()
        self.game_state = GameState()
        self.event_bus = event_bus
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
            world_bible_path=self.config.world_bible_path,
            voice_emitter=self.voice_emitter,
        )

        # Player agents (created after game state init)
        self.player_agents: Dict[str, PlayerAgentSDK] = {}
        self._latest_vote_explanations: Dict[str, str] = {}
        self._pending_ballot_rounds: Dict[str, Dict[str, Any]] = {}
        self._published_ballot_round_ids: Set[str] = set()

        # Memory managers
        self.memory_managers: Dict[str, MemoryManager] = {}

    def _emit_event(
        self, event_type: EventType, payload: Optional[Dict] = None
    ) -> None:
        """Emit a typed event and refresh the world snapshot. Never raises:
        event logging must not be able to change game outcomes."""
        if not self.event_bus:
            return
        try:
            self.event_bus.emit(
                event_type,
                day=self.game_state.day,
                phase=self.game_state.phase,
                payload=payload or {},
            )
            self.event_bus.write_snapshot(
                build_projection_from_state(self.game_state, self.event_bus.session_id)
            )
        except Exception as e:
            self.logger.warning(f"Event log emission failed ({event_type}): {e}")

    def _initialize_players(self) -> None:
        """Initialize players and assign roles using persona library."""
        import random
        from ..persona.persona_loader import PersonaLoader

        # Replace only roster-derived state while preserving this GameState instance
        # and its game history (the Game Master retains a reference to the state).
        self.game_state.players = []
        self.game_state.trust_matrix = None
        self.player_agents = {}
        self.memory_managers = {}

        # Load personas from library
        if self.config.personality_generation == "archetype":
            try:
                loader = PersonaLoader(self.config.persona_library_path)
                personas = loader.sample_personas(
                    count=self.config.total_players,
                    ensure_diversity=True,
                    max_per_archetype=2,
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
            agent = PlayerAgentSDK(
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
        """Run complete game asynchronously.

        Returns:
            Winner ("FAITHFUL" or "TRAITOR")
        """
        self.logger.info("=== TraitorSim Game Starting ===")

        # Initialize players
        self._initialize_players()

        # Game start announcement
        all_names = [p.name for p in self.game_state.players]
        traitor_names = [
            p.name for p in self.game_state.players if p.role == Role.TRAITOR
        ]
        faithful_names = [
            p.name for p in self.game_state.players if p.role == Role.FAITHFUL
        ]

        opening = await self.gm.announce_game_start_async(
            all_names, traitor_names, faithful_names
        )
        self.logger.info(f"\n{opening}\n")

        # Main game loop starts with Day 1 containing the first mission/roundtable
        # (Traitors are selected before this point per show canon; first breakfast
        # to reveal a murder happens on Day 2).
        self.game_state.day = 1

        if self.event_bus is None and getattr(self.config, "enable_event_log", True):
            session_override = os.environ.get("TRAITORSIM_SESSION_ID")
            self.event_bus = EventBus(session_id=session_override or None)
            self.logger.info(f"Event log session: {self.event_bus.session_id}")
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

        while self.game_state.day <= self.config.max_days:
            self.logger.info(f"\n{'='*60}")
            self.logger.info(f"DAY {self.game_state.day}")
            self.logger.info(f"{'='*60}\n")

            self._emit_event(EventType.DAY_STARTED, {"day": self.game_state.day})

            # In the real format, Day 1 starts with introductions/mission and no
            # overnight murder to reveal. Breakfast begins on Day 2.
            if self.game_state.day > 1:
                await self._run_breakfast_phase_async()

                winner = self.game_state.check_win_condition()
                if winner:
                    break

            await self._run_mission_phase_async()

            await self._run_social_phase_async()

            await self._run_roundtable_phase_async()

            winner = self.game_state.check_win_condition()
            if winner:
                break

            await self._run_turret_phase_async()

            # Check win condition
            winner = self.game_state.check_win_condition()
            if winner:
                break

            self.game_state.day += 1

        # Finale
        winner = self.game_state.check_win_condition()
        if not winner:
            self.logger.warning(f"Game reached max days ({self.config.max_days})")
            winner = (
                Role.FAITHFUL
                if len(self.game_state.alive_traitors) == 0
                else Role.TRAITOR
            )

        survivors = [p.name for p in self.game_state.alive_players]
        finale = await self.gm.announce_finale_async(winner.value.upper(), survivors)

        self.logger.info(f"\n{'='*60}")
        self.logger.info(finale)
        self.logger.info(f"{'='*60}\n")

        self.game_state.phase = GamePhase.ENDED
        self._emit_event(
            EventType.GAME_ENDED,
            {
                "winner": winner.value,
                "survivors": survivors,
                "prize_pot": self.game_state.prize_pot,
            },
        )

        return winner.value.upper()

    async def _run_breakfast_phase_async(self) -> None:
        """Breakfast phase: Announce murder victim."""
        self.game_state.phase = GamePhase.BREAKFAST
        self._emit_event(EventType.PHASE_CHANGED, {"phase": GamePhase.BREAKFAST.value})
        self.logger.info("--- Breakfast Phase ---")

        if self.game_state.last_murder_victim:
            narrative = await self.gm.announce_murder_async(
                self.game_state.last_murder_victim, self.game_state.day
            )
            self.logger.info(narrative)

            # Agents reflect on murder
            events = [f"{self.game_state.last_murder_victim} was murdered"]
            await self._parallel_reflection_async(events)

            # Clear last murder victim to avoid stale announcements
            self.game_state.last_murder_victim = None
        else:
            self.logger.info("No murder last night.")

    async def _run_mission_phase_async(self) -> None:
        """Mission phase: Execute mission challenge."""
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
        result = mission.execute()

        # Missions explicitly request zero, one, or many grants. The engine only
        # validates/applies that boundary; it does not invent an acquisition rule.
        shield_requests = self._normalize_mission_shield_requests(result)
        shield_maximum = load_ruleset("uk_s3")["shields"]["holders"]["maximum"]
        self.game_state.apply_shield_grants(
            shield_requests,
            awarded_day=self.game_state.day,
            maximum_holders=shield_maximum,
            enabled=self.config.enable_shields,
        )

        # Update prize pot
        self.game_state.prize_pot += result.earnings

        # GM announces results
        success_rate = sum(result.performance_scores.values()) / len(
            result.performance_scores
        )
        result_narrative = await self.gm.announce_mission_result_async(
            success_rate, result.earnings, self.game_state.day
        )
        self.logger.info(result_narrative)
        self.logger.info(f"Prize pot: ${self.game_state.prize_pot:,.0f}")

        # Award Seer power if available (UK/US style - top performer)
        if (
            self.config.enable_seer
            and self.game_state.day >= self.config.seer_available_day
        ):
            await self._award_seer_power(result.performance_scores)

        # Agents reflect on mission
        events = [
            f"Mission {'succeeded' if success_rate >= 0.5 else 'failed'}",
            f"${result.earnings:,.0f} added to pot",
        ]
        await self._parallel_reflection_async(events)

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

    async def _run_social_phase_async(self) -> None:
        """Social phase: Agents reflect privately. Seer may use power."""
        self.game_state.phase = GamePhase.SOCIAL
        self._emit_event(EventType.PHASE_CHANGED, {"phase": GamePhase.SOCIAL.value})
        self.logger.info("\n--- Social Phase ---")

        # Check if anyone has Seer power and wants to use it
        for player in self.game_state.alive_players:
            if getattr(player, "has_seer", False):
                # Seer holder can use their power during social phase
                await self._use_seer_power_async(player)

        events = ["Private reflection time"]
        await self._parallel_reflection_async(events)

    async def _award_seer_power(self, performance_scores: Dict[str, float]) -> None:
        """Award Seer power to top mission performer.

        Seer power (UK Series 3+, US Season 3+) allows one player to
        privately confirm another contestant's true role (Traitor or Faithful).

        Args:
            performance_scores: Dict mapping player_id -> performance (0.0-1.0)
        """
        # Only award if Seer is enabled and available
        if not self.config.enable_seer:
            return
        if self.game_state.day < self.config.seer_available_day:
            return
        # Only award if no one currently has Seer
        if getattr(self.game_state, "seer_holder", None):
            return
        if len(performance_scores) < 1:
            return

        # Top performer gets Seer
        sorted_performers = sorted(
            performance_scores.items(), key=lambda x: x[1], reverse=True
        )

        winner_id = sorted_performers[0][0]
        winner = self.game_state.get_player(winner_id)
        if not winner:
            return

        winner.has_seer = True
        self.game_state.seer_holder = winner.name

        self.logger.info(f"👁️  {winner.name} won the SEER POWER!")
        self.logger.info("   They can privately confirm one player's true role.")

    async def _use_seer_power_async(self, seer_player: Player) -> None:
        """Allow Seer holder to use their power.

        The Seer chooses a target and learns their true role.

        Args:
            seer_player: Player with Seer power
        """
        self.logger.info(f"\n👁️  SEER POWER: {seer_player.name} uses their ability")

        # Get target - use agent if available, otherwise pick highest suspicion
        agent = self.player_agents.get(seer_player.id)
        target_id = None

        if agent:
            # Use agent's suspicion to pick target
            suspicions = (
                agent.memory_manager.suspicion_levels if agent.memory_manager else {}
            )
            if suspicions:
                # Pick player with highest suspicion that we're uncertain about (0.3-0.7 range)
                uncertain = {
                    pid: sus
                    for pid, sus in suspicions.items()
                    if 0.3 <= sus <= 0.7 and pid != seer_player.id
                }
                if uncertain:
                    target_id = max(uncertain, key=uncertain.get)

        # Fallback: random target
        if not target_id:
            valid_targets = [
                p.id for p in self.game_state.alive_players if p.id != seer_player.id
            ]
            target_id = random.choice(valid_targets) if valid_targets else None

        if not target_id:
            self.logger.warning("Seer failed to choose target")
            return

        target_player = self.game_state.get_player(target_id)
        if not target_player:
            self.logger.error(f"Invalid Seer target: {target_id}")
            return

        # Reveal the truth to the Seer
        true_role = target_player.role.value.upper()
        self.logger.info(
            f"👁️  {seer_player.name} learns: {target_player.name} is a {true_role}"
        )

        # Update agent's suspicion based on truth
        if agent and agent.memory_manager:
            new_suspicion = 1.0 if true_role == "TRAITOR" else 0.0
            agent.memory_manager.update_suspicion(target_id, new_suspicion)
            self.logger.info(
                f"   Updated suspicion of {target_player.name} to {new_suspicion}"
            )

        # Consume the Seer power (one-time use)
        seer_player.has_seer = False
        self.game_state.seer_holder = None

        # Public announcement (vague - both can fabricate)
        self.logger.info(
            f"   {seer_player.name} and {target_player.name} had a private meeting..."
        )
        self.logger.info("   What was revealed? Only they know for sure.")

    async def _run_roundtable_phase_async(self) -> None:
        """Run Round Table mechanics and always clear ephemeral agent context."""
        try:
            await self._run_roundtable_phase_body_async()
        finally:
            self._clear_roundtable_contexts()

    async def _run_roundtable_phase_body_async(self) -> None:
        """Round Table phase: shared deliberation, private ballots, and reveal."""
        self.game_state.phase = GamePhase.ROUNDTABLE
        self._emit_event(EventType.PHASE_CHANGED, {"phase": GamePhase.ROUNDTABLE.value})
        self.logger.info("\n--- Round Table Phase ---")

        transcript = await self._run_public_deliberation_async()
        for agent in self.player_agents.values():
            if agent.player.alive:
                agent.tool_context["public_roundtable_transcript"] = [
                    dict(statement) for statement in transcript
                ]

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

        # Banish player
        banished_player.alive = False
        self.game_state.banished_players.append(banished_player.name)

        # Determine if we should reveal role (2025 rule: no reveal in endgame)
        alive_count = len(list(self.game_state.alive_players))
        is_endgame = alive_count <= self.config.final_player_count
        should_reveal_role = self.config.endgame_reveal_roles or not is_endgame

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
        public_vote_explanations = [
            dict(entry)
            for record in self.game_state.ballot_round_history
            if record["day"] == self.game_state.day
            for entry in record["public_explanations"]
        ]
        public_ballot_rounds = [
            dict(record)
            for record in self.game_state.ballot_round_history
            if record["day"] == self.game_state.day
        ]

        self._emit_event(
            EventType.VOTE_COMPLETED,
            {
                "votes": final_votes,
                "vote_counts": dict(final_vote_counts),
                "revote_triggered": tie_info.get("revote_triggered", False),
                "random_resolution": tie_info.get("random_resolution", False),
                "resolution": tie_info,
                "ballot_rounds": public_ballot_rounds,
                "public_vote_explanations": public_vote_explanations,
            },
        )
        self._emit_event(
            EventType.PLAYER_BANISHED,
            {
                "player_id": banished_player.id,
                "player_name": banished_player.name,
                "role": banished_player.role.value,
                "role_revealed": should_reveal_role,
            },
        )

        # Agents reflect
        events = [
            f"{banished_player.name} was banished",
            f"They were a {banished_player.role.value.upper()}",
        ]
        if tie_info.get("random_resolution"):
            events.append(
                "The runoff deadlock was resolved by the recorded deterministic random draw"
            )
        elif tie_info.get("revote_triggered"):
            events.append("Revote among tied players decided the banishment")
        await self._parallel_reflection_async(events)
        self._clear_roundtable_contexts()

    async def _run_public_deliberation_async(self) -> List[Dict[str, Any]]:
        """Run stable accusation and defence passes and retain their public record."""
        alive_players = sorted(
            self.game_state.alive_players, key=lambda player: player.id
        )
        transcript: List[Dict[str, Any]] = []

        for speaker in alive_players:
            transcript.append(
                await self._request_public_statement(
                    speaker, "accusation", transcript, []
                )
            )

        accused_ids = sorted(
            {
                statement["subject_id"]
                for statement in transcript
                if statement["stage"] == "accusation"
                and self.game_state.get_player(statement["subject_id"])
                and self.game_state.get_player(statement["subject_id"]).alive
            }
        )
        for accused_id in accused_ids:
            speaker = self.game_state.get_player(accused_id)
            accusation_ids = [
                statement["statement_id"]
                for statement in transcript
                if statement["stage"] == "accusation"
                and statement["subject_id"] == accused_id
            ]
            transcript.append(
                await self._request_public_statement(
                    speaker, "defence", transcript, accusation_ids
                )
            )

        self.game_state.roundtable_statement_history.extend(transcript)
        return transcript

    async def _request_public_statement(
        self,
        speaker: Player,
        stage: str,
        transcript: List[Dict[str, Any]],
        accusation_ids: List[str],
    ) -> Dict[str, Any]:
        """Request, validate, or deterministically replace one public statement."""
        agent = self.player_agents.get(speaker.id)
        candidate: Any = None
        if agent is not None:
            agent.tool_context["active_roundtable_stage"] = stage
            agent.tool_context["public_roundtable_transcript"] = [
                dict(statement) for statement in transcript
            ]
            agent.tool_context["required_response_statement_ids"] = list(accusation_ids)
            try:
                candidate = await agent.make_public_roundtable_statement_async(
                    stage,
                    [dict(statement) for statement in transcript],
                    accusation_statement_ids=list(accusation_ids),
                )
            except Exception:
                candidate = None
            finally:
                agent.tool_context.pop("active_roundtable_stage", None)
                agent.tool_context.pop("public_roundtable_transcript", None)
                agent.tool_context.pop("required_response_statement_ids", None)
                agent.tool_context.pop("roundtable_statement_result", None)

        if not self._valid_public_statement_candidate(
            speaker, stage, candidate, accusation_ids
        ):
            candidate = self._fallback_public_statement(speaker, stage, accusation_ids)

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
        self.logger.info(f"  {speaker.name} about {subject.name}: {statement['text']}")
        return statement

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
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > 500:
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
    ) -> Dict[str, Any]:
        """Build deterministic role-neutral public text from simulation concern."""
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
            agent.tool_context.pop("active_ballot_round", None)
            agent.tool_context.pop("public_ballot_rounds", None)
            agent.tool_context.pop("vote_result", None)
            agent.tool_context.pop("ballot_action_invalid", None)
            if hasattr(agent, "_last_vote_advisory"):
                delattr(agent, "_last_vote_advisory")
        self._pending_ballot_rounds.clear()
        self._latest_vote_explanations.clear()

    def schedule_recruitment_directive(
        self, *, night: int, mode: object, target_player_id: str
    ) -> RecruitmentDirective:
        """Host/director boundary for explicitly scheduling one recruitment night."""
        return self.game_state.schedule_recruitment_directive(
            night=night,
            mode=mode,
            target_player_id=target_player_id,
            enabled=self.config.enable_recruitment,
        )

    def _clear_recruitment_contexts(self) -> None:
        """Erase every private offer/result key from every contestant agent."""
        for agent in self.player_agents.values():
            agent.tool_context.pop("active_recruitment_offer", None)
            agent.tool_context.pop("recruitment_offer", None)
            agent.tool_context.pop("recruitment_decision_result", None)

    async def _resolve_night_async(self) -> None:
        """Authoritative exclusive switch between ordinary murder and recruitment."""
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
            expected_id = (
                f"recruitment-night-{directive.night:03d}-{mode.value}-"
                f"{directive.target_player_id}"
            )
            if directive.directive_id != expected_id:
                raise ValueError("Recruitment directive ID is malformed")
            target = self.game_state._validate_recruitment_participants(
                mode, directive.target_player_id
            )
        except (TypeError, ValueError) as error:
            directive.status = RecruitmentStatus.REJECTED
            directive.resolution = {"status": "rejected_runtime_validation"}
            self._clear_recruitment_contexts()
            raise ValueError(f"Invalid recruitment target or directive: {error}")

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
                decision = mode is RecruitmentMode.SOLE_TRAITOR_ULTIMATUM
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
                self.game_state.last_murder_victim = None
                history["shield_resolution"] = (
                    self.game_state.resolve_shields_for_murder_cycle(
                        self.game_state.day,
                        None,
                        no_attempt_reason="recruitment_replaced_ordinary_murder",
                    )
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
            self.game_state.last_murder_victim = None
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
        self.game_state.last_murder_victim = target.name
        history["night_path"] = "ultimatum_decline_target_murdered"
        self._emit_event(
            EventType.PLAYER_MURDERED,
            {"player_id": target.id, "player_name": target.name},
        )

    async def _run_turret_phase_async(self) -> None:
        """Enter the Turret and resolve exactly one authoritative night path."""
        self.game_state.phase = GamePhase.TURRET
        self._emit_event(EventType.PHASE_CHANGED, {"phase": GamePhase.TURRET.value})
        self.logger.info("\n--- Turret Phase ---")

        try:
            await self._resolve_night_async()
        finally:
            self._clear_recruitment_contexts()

    async def _run_ordinary_murder_async(self) -> None:
        """Unchanged B2a collaborative murder authority, reusable after acceptance."""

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
            self.game_state.last_murder_victim = None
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
            self.game_state.last_murder_victim = None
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
        self.game_state.murder_decision_history.append(decision)
        victim = self.game_state.get_player(victim_id)
        if victim is None:
            self.game_state.last_murder_victim = None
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
            self.game_state.last_murder_victim = None
            self.game_state.add_event(
                "SHIELD_PROTECTED",
                "turret",
                data={"visibility": "public_safe"},
                narrative="A Shield prevented the murder attempt.",
            )
            return

        victim.alive = False
        self.game_state.murdered_players.append(victim.name)
        self.game_state.last_murder_victim = victim.name

        self._emit_event(
            EventType.PLAYER_MURDERED,
            {"player_id": victim.id, "player_name": victim.name},
        )
        self.logger.info(f"Traitors murdered: {victim.name}")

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
        if round_type not in {"ordinary", "runoff"}:
            raise ValueError("ballot round_type must be ordinary or runoff")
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
                        return player_id, target, reasoning.strip()[:500]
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

    def _deterministic_tie_draw(
        self,
        initial_votes: Dict[str, str],
        runoff_votes: Dict[str, str],
        still_tied_ids: List[str],
    ) -> Dict[str, Any]:
        """Resolve a true second deadlock with reproducible SHA-256 evidence."""
        identity = load_ruleset("uk_s3")["identity"]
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

    # Synchronous wrapper
    def run_game(self) -> str:
        """Synchronous wrapper for run_game_async."""
        return asyncio.run(self.run_game_async())

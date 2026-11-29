"""Playable game engine for human-in-the-loop gameplay.

Extends the async game engine to support human players making decisions
via WebSocket connections.
"""

from dataclasses import dataclass
from datetime import datetime
import logging
import random
from typing import Any, Callable, Dict, List, Optional, Set

from .config import GameConfig
from .decision_registry import DecisionRegistry, DecisionType, get_decision_registry
from .enums import GamePhase, Role
from .game_engine_async import GameEngineAsync
from .game_state import Player, TrustMatrix
from .state_machine import (
    ActionKind,
    BanishmentStatus,
    MurderStatus,
    is_action_eligible,
    tally_votes,
)
from ..agents.player_agent_sdk import PlayerAgentSDK
from ..memory.memory_manager import MemoryManager


logger = logging.getLogger(__name__)


@dataclass
class HumanPlayerConfig:
    """Configuration for a human player."""

    player_id: str
    display_name: str
    role: Optional[Role] = None  # If None, assigned randomly


class PlayableGameEngine(GameEngineAsync):
    """Game engine that supports human players.

    Extends the async game engine to:
    1. Replace AI agents with human players for specific player slots
    2. Pause game execution when human decisions are needed
    3. Route decisions through the DecisionRegistry
    4. Broadcast game state updates to all connected clients
    """

    def __init__(
        self,
        config: Optional[GameConfig] = None,
        game_id: Optional[str] = None,
        human_player_configs: Optional[List[HumanPlayerConfig]] = None,
        decision_registry: Optional[DecisionRegistry] = None,
        broadcast_callback: Optional[Callable[[str, Dict], Any]] = None,
        send_to_player_callback: Optional[Callable[[str, str, Dict], Any]] = None,
    ):
        super().__init__(config)

        self.game_id = game_id or f"game_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        self.human_player_ids: Set[str] = set()
        self.human_configs: Dict[str, HumanPlayerConfig] = {}

        # Set up decision registry
        self.decision_registry = decision_registry or get_decision_registry()
        if broadcast_callback:
            self.decision_registry.set_broadcast_callback(broadcast_callback)
        if send_to_player_callback:
            self.decision_registry.set_send_to_player_callback(send_to_player_callback)

        # Store callbacks for direct use
        self._broadcast = broadcast_callback
        self._send_to_player = send_to_player_callback

        # Configure human players
        if human_player_configs:
            for hp_config in human_player_configs:
                self.human_player_ids.add(hp_config.player_id)
                self.human_configs[hp_config.player_id] = hp_config

        logger.info(
            f"PlayableGameEngine initialized: {len(self.human_player_ids)} human players, "
            f"{self.config.total_players - len(self.human_player_ids)} AI players"
        )

    def _initialize_players(self) -> None:
        """Initialize players with human/AI mix using canonical List[Player] storage."""
        from ..persona.persona_loader import PersonaLoader

        human_count = len(self.human_configs)
        ai_count = self.config.total_players - human_count

        if human_count > self.config.total_players:
            raise ValueError(
                f"Too many human players: {human_count} > {self.config.total_players}"
            )

        self.game_state.players.clear()

        # Create human players
        for player_id, hp_config in self.human_configs.items():
            player = Player(
                id=player_id,
                name=hp_config.display_name,
                role=hp_config.role or Role.FAITHFUL,
                is_human=True,
            )
            self.game_state.players.append(player)
            memory_manager = MemoryManager(player, self.config)
            memory_manager.initialize()
            self.memory_managers[player_id] = memory_manager

        # Load personas for AI players
        ai_personas: List[Dict[str, Any]] = []
        if ai_count > 0:
            try:
                loader = PersonaLoader(self.config.persona_library_path)
                ai_personas = loader.sample_personas(
                    count=ai_count,
                    ensure_diversity=True,
                    max_per_archetype=2,
                )
            except Exception as e:
                logger.warning(f"Failed to load personas: {e}. Using random generation.")
                ai_personas = self._generate_default_personas(ai_count)

        # Create AI players with collision-free IDs (never colliding with human IDs)
        used_ids: Set[str] = {p.id for p in self.game_state.players} | self.human_player_ids
        next_ai_idx = 0
        for i, persona in enumerate(ai_personas):
            while f"player_{next_ai_idx:02d}" in used_ids:
                next_ai_idx += 1
            player_id = f"player_{next_ai_idx:02d}"
            used_ids.add(player_id)
            next_ai_idx += 1
            player = Player(
                id=player_id,
                name=persona.get("name", f"AI Player {i + 1}"),
                role=Role.FAITHFUL,
                personality=persona.get("personality") or {},
                stats=persona.get("stats") or {},
                is_human=False,
            )
            self.game_state.players.append(player)
            memory_manager = MemoryManager(player, self.config)
            memory_manager.initialize()
            self.memory_managers[player_id] = memory_manager
            self.player_agents[player_id] = PlayerAgentSDK(
                player=player,
                game_state=self.game_state,
                memory_manager=memory_manager,
                config=self.config,
            )

        # Assign traitor roles (respecting any explicitly pre-assigned human roles)
        self._assign_roles()

        # Initialize trust matrix
        self.game_state.trust_matrix = TrustMatrix([p.id for p in self.game_state.players])

        logger.info(f"Initialized {len(self.game_state.players)} players")

    def _assign_roles(self) -> None:
        """Assign Traitor roles up to config.num_traitors, preserving explicit human roles."""
        existing_traitors = [p for p in self.game_state.players if p.role == Role.TRAITOR]
        remaining_needed = max(0, self.config.num_traitors - len(existing_traitors))
        candidates = [
            p
            for p in self.game_state.players
            if p.role != Role.TRAITOR
            and not (
                p.id in self.human_configs
                and self.human_configs[p.id].role is not None
            )
        ]
        if remaining_needed > 0 and candidates:
            chosen = random.sample(candidates, min(remaining_needed, len(candidates)))
            for player in chosen:
                player.role = Role.TRAITOR

    def can_execute_action(self, player: Player, action: ActionKind) -> bool:
        """Enforce the formally verified ROLE_PHASE_ACTIONS eligibility guard at runtime."""
        return is_action_eligible(self.game_state.phase, player.role, player.alive, action)

    def _generate_default_personas(self, count: int) -> List[Dict[str, Any]]:
        """Generate default personas when library is unavailable."""
        personas = []
        for i in range(count):
            personas.append({
                "name": f"AI Player {i + 1}",
                "personality": {
                    "openness": random.uniform(0.3, 0.7),
                    "conscientiousness": random.uniform(0.3, 0.7),
                    "extraversion": random.uniform(0.3, 0.7),
                    "agreeableness": random.uniform(0.3, 0.7),
                    "neuroticism": random.uniform(0.3, 0.7),
                },
                "stats": {
                    "intellect": random.uniform(0.3, 0.8),
                    "dexterity": random.uniform(0.3, 0.8),
                    "social_influence": random.uniform(0.3, 0.8),
                },
            })
        return personas

    async def run_game(self) -> str:
        """Run the game with human players, broadcasting lifecycle updates."""
        logger.info(f"Starting playable game: {self.game_id}")
        await self._broadcast_game_state("game_started")

        try:
            result = await super().run_game_async()
            await self._broadcast_game_state("game_ended", {"winner": result})
            return result
        except Exception as e:
            logger.error(f"Game error: {e}")
            await self._broadcast_game_state("game_error", {"error": str(e)})
            raise
        finally:
            self.decision_registry.cleanup_game(self.game_id)

    async def _run_roundtable_phase_async(self) -> None:
        """Run roundtable phase with human voting support."""
        self.game_state.transition_to(GamePhase.ROUNDTABLE)
        await self._broadcast_game_state("phase_started", {"phase": "roundtable"})

        candidates = self._get_banishment_candidates()
        votes: Dict[str, str] = {}

        for player in self.game_state.players:
            if not self.can_execute_action(player, ActionKind.CAST_VOTE):
                continue
            player_id = player.id
            eligible = [cid for cid in candidates if cid != player_id]
            if not eligible:
                continue

            if player_id in self.human_player_ids:
                try:
                    vote_result = await self.decision_registry.request_decision(
                        game_id=self.game_id,
                        player_id=player_id,
                        decision_type=DecisionType.VOTE,
                        context={
                            "phase": "roundtable",
                            "candidates": [
                                {
                                    "id": cid,
                                    "name": self.game_state.get_player(cid).name,
                                }
                                for cid in eligible
                                if self.game_state.get_player(cid)
                            ],
                            "day": self.game_state.day,
                        },
                        timeout_seconds=120,
                    )

                    if vote_result.get("timeout") or vote_result.get("cancelled"):
                        logger.warning(f"Human player {player_id} did not vote in time; using fallback")
                        vote = await self._get_ai_vote(player_id, eligible)
                    else:
                        vote = vote_result.get("target_player_id") or vote_result.get("vote")
                except Exception as e:
                    logger.error(f"Error getting human vote: {e}")
                    vote = await self._get_ai_vote(player_id, eligible)
            else:
                vote = await self._get_ai_vote(player_id, eligible)

            if vote in eligible:
                votes[player_id] = vote
                await self._broadcast_game_state("vote_cast", {
                    "player_id": player_id,
                    "voted_for": vote,
                })
            elif vote is not None:
                logger.warning(
                    "Rejected ineligible/self vote from %s targeting %r",
                    player_id,
                    vote,
                )

        await self._process_votes(votes)
        await self._broadcast_game_state("phase_ended", {"phase": "roundtable"})

    async def _run_turret_phase_async(self) -> None:
        """Run turret phase with human traitor support."""
        self.game_state.transition_to(GamePhase.TURRET)
        await self._broadcast_game_state("phase_started", {"phase": "turret"})

        eligible_traitors = [
            p
            for p in self.game_state.players
            if self.can_execute_action(p, ActionKind.CHOOSE_MURDER)
        ]
        traitors = [p.id for p in eligible_traitors]
        if not traitors:
            logger.info("No eligible traitors remaining")
            self.game_state.last_murder_victim = None
            return

        candidates = [p.id for p in self.game_state.alive_faithful]
        if not candidates:
            logger.info("No faithful remaining to murder")
            self.game_state.last_murder_victim = None
            return

        deciding_traitor = traitors[0]
        deciding_player = self.game_state.get_player(deciding_traitor)
        if deciding_player is None or not self.can_execute_action(
            deciding_player, ActionKind.CHOOSE_MURDER
        ):
            self.game_state.last_murder_victim = None
            return

        if deciding_traitor in self.human_player_ids:
            try:
                murder_result = await self.decision_registry.request_decision(
                    game_id=self.game_id,
                    player_id=deciding_traitor,
                    decision_type=DecisionType.MURDER,
                    context={
                        "phase": "turret",
                        "candidates": [
                            {"id": cid, "name": self.game_state.get_player(cid).name}
                            for cid in candidates
                            if self.game_state.get_player(cid)
                        ],
                        "day": self.game_state.day,
                        "fellow_traitors": [
                            {"id": tid, "name": self.game_state.get_player(tid).name}
                            for tid in traitors
                            if tid != deciding_traitor and self.game_state.get_player(tid)
                        ],
                    },
                    timeout_seconds=120,
                )

                if murder_result.get("timeout") or murder_result.get("cancelled"):
                    victim_id = random.choice(candidates)
                else:
                    victim_id = murder_result.get("target_player_id") or murder_result.get("target")
                    if victim_id not in candidates:
                        victim_id = random.choice(candidates)
            except Exception as e:
                logger.error(f"Error getting human murder decision: {e}")
                victim_id = random.choice(candidates)
        else:
            victim_id = await self._get_ai_murder_decision(deciding_traitor, candidates)

        if victim_id and self.can_execute_action(deciding_player, ActionKind.CHOOSE_MURDER):
            outcome = self.game_state.murder_player(victim_id, record_by="name")
            if outcome.status == MurderStatus.MURDERED and outcome.player:
                await self._broadcast_game_state("murder", {
                    "victim_id": outcome.player.id,
                    "victim_name": outcome.player.name,
                })

        await self._broadcast_game_state("phase_ended", {"phase": "turret"})

    async def _get_ai_vote(self, player_id: str, candidates: List[str]) -> str:
        """Get a vote from an AI player."""
        agent = self.player_agents.get(player_id)
        if agent:
            try:
                vote = await agent.cast_vote_async()
                if vote in candidates:
                    return vote
            except Exception as e:
                logger.error(f"AI vote error: {e}")
        return random.choice(candidates)

    async def _get_ai_murder_decision(self, traitor_id: str, candidates: List[str]) -> str:
        """Get murder decision from AI traitor."""
        agent = self.player_agents.get(traitor_id)
        if agent:
            try:
                target = await agent.choose_murder_victim_async()
                if target in candidates:
                    return target
            except Exception as e:
                logger.error(f"AI murder decision error: {e}")
        return random.choice(candidates)

    def _get_banishment_candidates(self) -> List[str]:
        """Get list of alive player IDs eligible for banishment."""
        return [p.id for p in self.game_state.alive_players]

    async def _process_votes(self, votes: Dict[str, str]) -> None:
        """Process votes and banish player via single-owner GameState mutation."""
        eligible_votes: Dict[str, str] = {}
        for voter_id, target_id in votes.items():
            voter = self.game_state.get_player(voter_id)
            if (
                voter is not None
                and voter_id != target_id
                and self.can_execute_action(voter, ActionKind.CAST_VOTE)
            ):
                eligible_votes[voter_id] = target_id

        tally = tally_votes(eligible_votes, self.game_state.players, apply_dagger=True)
        if not tally.top_candidates:
            return

        if not tally.is_tie and tally.winner_id:
            banished_id = tally.winner_id
        else:
            banished_id = self._resolve_tie(list(tally.top_candidates), eligible_votes)

        if banished_id:
            outcome = self.game_state.banish_player(
                banished_id,
                record_by="name",
                shield_blocks_banishment=(self.config.shield_power == "murder_and_banishment"),
            )
            self.game_state.clear_daggers()
            if outcome.status == BanishmentStatus.BANISHED and outcome.player:
                await self._broadcast_game_state("banishment", {
                    "player_id": outcome.player.id,
                    "player_name": outcome.player.name,
                    "role": outcome.player.role.value,
                    "votes": tally.counts.get(banished_id, 0),
                })

    def _resolve_tie(self, tied: List[str], all_votes: Dict[str, str]) -> Optional[str]:
        """Resolve a tie in voting."""
        if not tied:
            return None
        return random.choice(tied)

    async def _broadcast_game_state(self, event_type: str, data: Optional[Dict[str, Any]] = None) -> None:
        """Broadcast game state update to all connected clients."""
        if not self._broadcast:
            return

        message = {
            "type": "game_event",
            "event": event_type,
            "game_id": self.game_id,
            "data": data or {},
        }

        try:
            await self._broadcast(self.game_id, message)
        except Exception as e:
            logger.error(f"Failed to broadcast game state: {e}")

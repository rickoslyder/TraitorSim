"""WebSocket hub for managing live game connections.

Coordinates WebSocket connections between human players and the PlayableGameEngine.
Each connection is tagged with a monotonic ``generation`` so a stale socket's
disconnect handler can NEVER unregister a newly reconnected player's socket.

Formally modeled in ``formal/tla/WebSocketHubReconnect.tla``.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import WebSocket

WS_SEND_TIMEOUT_SECONDS = 2.0
WS_CLOSE_TIMEOUT_SECONDS = 1.0

try:
    from traitorsim.core.enums import Role
except ImportError:
    from src.traitorsim.core.enums import Role


logger = logging.getLogger(__name__)


@dataclass
class GameConnection:
    """Represents a generation-tagged WebSocket connection for a player."""

    websocket: WebSocket
    player_id: str
    game_id: str
    connected_at: Optional[str] = None
    generation: int = 0

    def __post_init__(self):
        if self.connected_at is None:
            self.connected_at = datetime.now(timezone.utc).isoformat()


class WebSocketHub:
    """Hub for managing WebSocket connections and routing game events.

    Key concurrency guarantees:
    - Monotonic ``generation`` per connection prevents old-socket ``finally``
      disconnects from clobbering a newer active connection for the same player.
    - Broadcast iterates over an immutable snapshot of connections so concurrent
      reconnects/disconnects cannot mutate the dict mid-iteration.
    """

    def __init__(self):
        # game_id -> {player_id -> GameConnection}
        self.connections: Dict[str, Dict[str, GameConnection]] = {}
        # game_id -> PlayableGameEngine
        self.active_games: Dict[str, Any] = {}
        # player_id -> session metadata
        self.player_sessions: Dict[str, Dict[str, Any]] = {}
        self._generation_counter: int = 0

        logger.info("WebSocketHub initialized")

    def _next_generation(self) -> int:
        self._generation_counter += 1
        return self._generation_counter

    async def connect(self, connection: GameConnection) -> bool:
        """Register a new WebSocket connection with a fresh generation token."""
        game_id = connection.game_id
        player_id = connection.player_id

        if game_id not in self.connections:
            self.connections[game_id] = {}

        # Assign new generation and register BEFORE awaiting old socket close,
        # so if closing the old socket yields and runs its finally: disconnect(),
        # the generation fence preserves the new connection.
        old_conn = self.connections[game_id].get(player_id)
        connection.generation = self._next_generation()
        self.connections[game_id][player_id] = connection
        self.player_sessions[player_id] = {
            "game_id": game_id,
            "connected_at": connection.connected_at,
            "generation": connection.generation,
        }

        if old_conn is not None and old_conn is not connection:
            logger.warning(
                "Player %s reconnected to game %s (gen %d -> %d); closing prior socket",
                player_id,
                game_id,
                old_conn.generation,
                connection.generation,
            )
            try:
                await asyncio.wait_for(
                    old_conn.websocket.close(),
                    timeout=WS_CLOSE_TIMEOUT_SECONDS,
                )
            except Exception:
                pass

        logger.info(
            "Player %s connected to game %s (gen=%d)",
            player_id,
            game_id,
            connection.generation,
        )
        return True

    async def disconnect(
        self,
        game_id: str,
        player_id: str,
        *,
        connection: Optional[GameConnection] = None,
        generation: Optional[int] = None,
    ) -> bool:
        """Remove a WebSocket connection only if identity/generation still matches."""
        game_conns = self.connections.get(game_id)
        if not game_conns or player_id not in game_conns:
            return False

        current = game_conns[player_id]
        if connection is not None and current is not connection:
            logger.debug(
                "Ignoring stale disconnect for %s in %s (conn gen=%d, active gen=%d)",
                player_id,
                game_id,
                connection.generation,
                current.generation,
            )
            return False
        if generation is not None and current.generation != generation:
            logger.debug(
                "Ignoring stale disconnect for %s in %s (gen=%d, active gen=%d)",
                player_id,
                game_id,
                generation,
                current.generation,
            )
            return False

        del game_conns[player_id]
        if not game_conns:
            self.connections.pop(game_id, None)

        session = self.player_sessions.get(player_id)
        if session and session.get("generation") == current.generation:
            del self.player_sessions[player_id]

        logger.info(
            "Player %s disconnected from game %s (gen=%d)",
            player_id,
            game_id,
            current.generation,
        )
        return True

    async def broadcast_to_game(self, game_id: str, message: Dict[str, Any]):
        """Broadcast a message to all players currently in a game concurrently."""
        game_conns = self.connections.get(game_id)
        if not game_conns:
            return

        snapshot = list(game_conns.items())

        async def _send_one(player_id: str, conn: GameConnection) -> Optional[GameConnection]:
            try:
                await asyncio.wait_for(
                    conn.websocket.send_json(message),
                    timeout=WS_SEND_TIMEOUT_SECONDS,
                )
                return None
            except Exception as e:
                logger.error("Failed to send to %s: %s", player_id, e)
                return conn

        results = await asyncio.gather(
            *(_send_one(player_id, conn) for player_id, conn in snapshot),
            return_exceptions=True,
        )
        for (_, conn), res in zip(snapshot, results):
            if res is not None:
                await self.disconnect(game_id, conn.player_id, connection=conn)

    async def send_to_player(self, game_id: str, player_id: str, message: Dict[str, Any]):
        """Send a message to a specific player."""
        game_conns = self.connections.get(game_id)
        if not game_conns:
            return

        conn = game_conns.get(player_id)
        if not conn:
            logger.warning("Player %s not connected to game %s", player_id, game_id)
            return

        try:
            await asyncio.wait_for(
                conn.websocket.send_json(message),
                timeout=WS_SEND_TIMEOUT_SECONDS,
            )
        except Exception as e:
            logger.error("Failed to send to %s: %s", player_id, e)
            await self.disconnect(game_id, player_id, connection=conn)

    async def handle_player_message(
        self,
        game_id: str,
        player_id: str,
        message: Dict[str, Any],
    ):
        """Handle an incoming message from a player."""
        msg_type = message.get("type")

        if msg_type == "action":
            await self._handle_player_action(game_id, player_id, message.get("data", {}))
        elif msg_type == "ping":
            await self.send_to_player(game_id, player_id, {"type": "pong"})
        elif msg_type == "get_state":
            await self._send_game_state(game_id, player_id)
        else:
            logger.warning("Unknown message type from %s: %s", player_id, msg_type)

    async def _handle_player_action(self, game_id: str, player_id: str, action_data: Dict[str, Any]):
        """Handle a player action/decision submission."""
        try:
            from traitorsim.core.decision_registry import get_decision_registry
        except ImportError:
            from src.traitorsim.core.decision_registry import get_decision_registry

        registry = get_decision_registry()
        success = await registry.submit_decision(
            game_id=game_id,
            player_id=player_id,
            decision_data=action_data,
        )

        if success:
            await self.send_to_player(game_id, player_id, {
                "type": "action_ack",
                "decision_id": action_data.get("decision_id"),
            })
        else:
            await self.send_to_player(game_id, player_id, {
                "type": "action_error",
                "error": "Failed to process action",
            })

    async def _send_game_state(self, game_id: str, player_id: str):
        """Send current game state to a player."""
        engine = self.active_games.get(game_id)
        if not engine:
            await self.send_to_player(game_id, player_id, {
                "type": "error",
                "error": "Game not found",
            })
            return

        state = self._build_game_state(engine, player_id)
        await self.send_to_player(game_id, player_id, {
            "type": "game_state",
            "data": state,
        })

    def _iter_players(self, game_state: Any) -> List[Any]:
        players = getattr(game_state, "players", [])
        if isinstance(players, dict):
            return list(players.values())
        return list(players)

    @staticmethod
    def _role_value(player: Any) -> Optional[str]:
        role = getattr(player, "role", None)
        if role is None:
            return None
        val = getattr(role, "value", role)
        return str(val).lower()

    def _build_game_state(self, engine: Any, player_id: str) -> Dict[str, Any]:
        """Build perspective-filtered game state for a specific player."""
        all_players = self._iter_players(engine.game_state)
        player = next((p for p in all_players if p.id == player_id), None)
        if not player:
            return {"error": "Player not found"}

        alive_count = sum(1 for p in all_players if p.alive)
        player_role_val = self._role_value(player)
        is_player_traitor = player_role_val == "traitor"
        fellow_traitors = [
            {"id": p.id, "name": p.name, "alive": p.alive}
            for p in all_players
            if is_player_traitor and self._role_value(p) == "traitor" and p.id != player_id
        ]

        state: Dict[str, Any] = {
            "gameId": engine.game_id,
            "game_id": engine.game_id,
            "day": engine.game_state.day,
            "phase": engine.game_state.phase.value if engine.game_state.phase else None,
            "prizePot": engine.game_state.prize_pot,
            "prize_pot": engine.game_state.prize_pot,
            "alive_count": alive_count,
            "status": "completed"
            if getattr(engine.game_state.phase, "value", "") == "game_ended"
            else "in_progress",
            "my_player_id": player.id,
            "my_role": player_role_val.upper() if player_role_val else None,
            "my_alive": player.alive,
            "fellow_traitors": fellow_traitors,
            "players": [],
            "my_player": {
                "id": player.id,
                "name": player.name,
                "role": player_role_val,
                "alive": player.alive,
                "has_shield": player.has_shield,
            },
        }

        for p in all_players:
            p_role_val = self._role_value(p)
            player_info: Dict[str, Any] = {
                "id": p.id,
                "name": p.name,
                "alive": p.alive,
                "isAlive": p.alive,
                "hasShield": getattr(p, "has_shield", False),
                "has_shield": getattr(p, "has_shield", False),
            }

            if is_player_traitor and p_role_val == "traitor":
                player_info["role"] = "TRAITOR"
            elif not p.alive and p_role_val:
                player_info["role"] = p_role_val.upper()
            elif p.id == player_id and p_role_val:
                player_info["role"] = p_role_val.upper()

            state["players"].append(player_info)

        return state

    def register_game_engine(self, game_id: str, engine: Any):
        """Register a game engine for a game."""
        self.active_games[game_id] = engine
        logger.info("Registered game engine for %s", game_id)

    def unregister_game(self, game_id: str):
        """Unregister a game and clean up connections."""
        self.active_games.pop(game_id, None)
        conns = self.connections.pop(game_id, {})
        for pid, conn in conns.items():
            session = self.player_sessions.get(pid)
            if session and session.get("generation") == conn.generation:
                self.player_sessions.pop(pid, None)
        logger.info("Unregistered game %s", game_id)

    def get_game_stats(self, game_id: str) -> Dict[str, Any]:
        """Get statistics for a game."""
        engine = self.active_games.get(game_id)
        total_players = len(self._iter_players(engine.game_state)) if engine else 0
        return {
            "connected_players": len(self.connections.get(game_id, {})),
            "total_players": total_players,
            "is_active": game_id in self.active_games,
        }


_hub: Optional[WebSocketHub] = None


def get_hub() -> WebSocketHub:
    """Get or create the global WebSocket hub."""
    global _hub
    if _hub is None:
        _hub = WebSocketHub()
    return _hub


def reset_hub():
    """Reset the global hub (useful for testing)."""
    global _hub
    _hub = None

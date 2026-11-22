"""Player agent backend protocol and factory.

TraitorSim remains the authoritative game engine. Backends only supply player
cognition (vote/murder/reflection). The default backend is the existing
Claude Agent SDK path.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Protocol, cast

from ..core.config import GameConfig
from ..core.game_state import GameState, Player
from ..memory.memory_manager import MemoryManager
from .player_agent_sdk import PlayerAgentSDK

CLAUDE_SDK_BACKEND = "claude_sdk"
CONCORDIA_BACKEND = "concordia"
SUPPORTED_AGENT_BACKENDS = (CLAUDE_SDK_BACKEND, CONCORDIA_BACKEND)


class UnknownAgentBackendError(ValueError):
    """Raised when GameConfig.agent_backend is not a supported value."""


class PlayerBackend(Protocol):
    """Engine-facing player cognition surface used by GameEngineAsync."""

    player: Player
    game_state: GameState
    memory_manager: Optional[MemoryManager]

    async def cast_vote_async(self) -> Optional[str]: ...

    async def choose_murder_victim_async(
        self,
        allowed_target_ids: Optional[Iterable[str]] = None,
        prior_proposals: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[str]: ...

    async def decide_pardon_async(
        self, *, day: int, banished_player_id: str
    ) -> Optional[bool]: ...

    async def reflect_on_day_async(self, events: List[str]) -> None: ...


def ensure_supported_agent_backend(name: str) -> str:
    """Reject unknown backends before the engine mutates game state."""
    if name not in SUPPORTED_AGENT_BACKENDS:
        raise UnknownAgentBackendError(
            f"Unknown agent_backend {name!r}. "
            f"Supported values: {list(SUPPORTED_AGENT_BACKENDS)}"
        )
    return name


def ensure_concordia_runtime() -> None:
    """Fail closed if the optional Concordia extra/runtime is unavailable."""
    from .concordia_player_backend import ensure_concordia_runtime as _ensure

    _ensure()


def create_player_backend(
    player: Player,
    game_state: GameState,
    memory_manager: Optional[MemoryManager] = None,
    *,
    config: Optional[GameConfig] = None,
    voice_emitter=None,
    language_model=None,
    embedder=None,
    entity=None,
) -> PlayerBackend:
    """Construct the configured player backend.

    Concordia imports stay inside the Concordia adapter so the default
    `claude_sdk` path does not require that optional extra.
    """
    config = config or GameConfig()
    backend = ensure_supported_agent_backend(config.agent_backend)
    if backend == CLAUDE_SDK_BACKEND:
        return cast(
            PlayerBackend,
            PlayerAgentSDK(
                player,
                game_state,
                memory_manager,
                voice_emitter=voice_emitter,
                config=config,
            ),
        )
    if backend == CONCORDIA_BACKEND:
        from .concordia_player_backend import ConcordiaPlayerBackend

        return cast(
            PlayerBackend,
            ConcordiaPlayerBackend(
                player=player,
                game_state=game_state,
                memory_manager=memory_manager,
                config=config,
                entity=entity,
                language_model=language_model,
                embedder=embedder,
            ),
        )
    raise UnknownAgentBackendError(
        f"Unknown agent_backend {backend!r}. "
        f"Supported values: {list(SUPPORTED_AGENT_BACKENDS)}"
    )

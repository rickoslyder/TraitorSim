"""Optional Concordia player cognition adapter.

Concordia is never the game master, world, or rules engine. This adapter
projects a POV-safe public observation, asks a Concordia entity for a bounded
choice, and post-validates through existing TraitorSim MCP tools before any
value is returned to the engine.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import sys
from types import SimpleNamespace
from typing import Any, Callable, Optional, Sequence

import numpy as np
from numpy.typing import NDArray

from ..core.config import GameConfig
from ..core.game_state import GameState, Player
from ..mcp.game_tools import cast_vote, choose_murder_victim
from ..memory.memory_manager import MemoryManager

_PUBLIC_EVENT_FIELDS = ("day", "phase", "type")
_PUBLIC_EVENT_TYPES = frozenset({"BREAKFAST_ORDER", "MISSION_COMPLETE", "VOTE_TALLY"})


class ConcordiaUnavailableError(RuntimeError):
    """Raised when the Concordia extra or Python 3.12+ runtime is missing."""


class InvalidPlayerActionError(ValueError):
    """Raised when model/entity output is not a currently legal action."""


def ensure_concordia_runtime() -> None:
    """Import-check Concordia without constructing an entity or calling a model."""
    if sys.version_info < (3, 12):
        raise ConcordiaUnavailableError(
            "Concordia backend requires Python >=3.12 and the optional extra "
            "`pip install 'traitorsim[concordia]'`."
        )
    try:
        import concordia  # noqa: F401
        from concordia.prefabs.entity import rational as _rational  # noqa: F401
    except ImportError as exc:
        raise ConcordiaUnavailableError(
            "Concordia backend requires Python >=3.12 and the optional extra "
            "`pip install 'traitorsim[concordia]'`."
        ) from exc


def _tool_error_text(result: dict) -> str:
    content = result.get("content") or []
    if content and isinstance(content[0], dict):
        return str(content[0].get("text") or "invalid player action")
    return "invalid player action"


def legal_vote_targets(game_state: GameState, player: Player) -> list[str]:
    return [p.id for p in game_state.alive_players if p.id != player.id]


def legal_murder_targets(game_state: GameState, player: Player) -> list[str]:
    return [p.id for p in game_state.alive_faithful]


def project_public_observation(game_state: GameState, observer: Player) -> str:
    """Serialize public, role-safe observation. Never dump GameState wholesale."""
    phase = (
        game_state.phase.value
        if hasattr(game_state.phase, "value")
        else str(game_state.phase)
    )
    public_events = []
    for event in game_state.events or []:
        if not isinstance(event, dict):
            continue
        if event.get("type") not in _PUBLIC_EVENT_TYPES:
            continue
        public_events.append({key: event.get(key) for key in _PUBLIC_EVENT_FIELDS})
    payload = {
        "day": game_state.day,
        "phase": phase,
        "prize_pot": float(game_state.prize_pot),
        "alive_players": [
            {"id": p.id, "name": p.name} for p in game_state.alive_players
        ],
        "last_murder_victim": game_state.last_murder_victim,
        "recent_banishments": (
            list(game_state.banished_players[-3:])
            if game_state.banished_players
            else []
        ),
        "public_events": public_events,
        "observer_id": observer.id,
        "observer_name": observer.name,
    }
    return json.dumps(payload, indent=2)


def deterministic_local_embedder(text: str) -> NDArray[np.float64]:
    """Offline, deterministic embeddings. No network and no extra model files."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    values: NDArray[np.float64] = np.frombuffer(digest, dtype=np.uint8).astype(
        np.float64
    )
    vec: NDArray[np.float64] = np.resize(values, 8)
    norm = float(np.linalg.norm(vec))
    return np.asarray(vec / (norm or 1.0), dtype=np.float64)


def build_gemini_language_model(config: GameConfig, model_cls=None):
    """Construct a Concordia Gemini wrapper from existing config. No model call."""
    cls = model_cls
    if cls is None:
        ensure_concordia_runtime()
        from concordia.contrib.language_models.google.gemini_model import (
            GeminiModel,
        )

        cls = GeminiModel
    api_key = config.gemini_api_key or os.environ.get("GEMINI_API_KEY")
    return cls(model_name=config.gemini_model, api_key=api_key)


def _load_concordia():
    ensure_concordia_runtime()
    from concordia.associative_memory import basic_associative_memory
    from concordia.prefabs.entity import rational as rational_prefab
    from concordia.typing import entity as entity_lib

    return SimpleNamespace(
        AssociativeMemoryBank=basic_associative_memory.AssociativeMemoryBank,
        RationalEntity=rational_prefab.Entity,
        entity_lib=entity_lib,
    )


def _private_goal(player: Player) -> str:
    """Own role is private knowledge already permitted by TraitorSim."""
    if player.role.value == "traitor":
        return (
            f"You are {player.name}, a Traitor on The Traitors. "
            "Help the Traitors survive. Never reveal hidden roles of others."
        )
    return (
        f"You are {player.name}, a Faithful on The Traitors. "
        "Identify Traitors using only public information."
    )


class ConcordiaPlayerBackend:
    """Concordia-backed player cognition with TraitorSim validation."""

    def __init__(
        self,
        player: Player,
        game_state: GameState,
        memory_manager: Optional[MemoryManager] = None,
        *,
        config: Optional[GameConfig] = None,
        entity: Any = None,
        language_model: Any = None,
        embedder: Optional[Callable[[str], NDArray[np.float64]]] = None,
    ):
        self.player = player
        self.game_state = game_state
        self.memory_manager = memory_manager
        self.config = config or GameConfig()
        self._language_model = language_model
        self._embedder = embedder or deterministic_local_embedder
        self._entity = entity
        if self._entity is None:
            self._entity = self._build_entity()

    def _build_entity(self):
        concordia = _load_concordia()
        model = self._language_model
        if model is None:
            model = build_gemini_language_model(self.config)
            self._language_model = model
        memory_bank = concordia.AssociativeMemoryBank(sentence_embedder=self._embedder)
        prefab = concordia.RationalEntity(
            params={
                "name": self.player.name,
                "goal": _private_goal(self.player),
                "randomize_choices": False,
                "prefix_entity_name": False,
            }
        )
        return prefab.build(model=model, memory_bank=memory_bank)

    def _choice_spec(self, call_to_action: str, options: Sequence[str], tag: str):
        options_tuple = tuple(options)
        try:
            entity_lib = _load_concordia().entity_lib
        except ConcordiaUnavailableError:
            return SimpleNamespace(
                call_to_action=call_to_action,
                options=options_tuple,
                tag=tag,
                output_type="choice",
            )
        return entity_lib.choice_action_spec(
            call_to_action=call_to_action,
            options=options_tuple,
            tag=tag,
        )

    def _observe_public(self) -> None:
        self._entity.observe(project_public_observation(self.game_state, self.player))

    def _request_choice(
        self, call_to_action: str, options: Sequence[str], tag: str
    ) -> str:
        if not options:
            raise InvalidPlayerActionError(f"No legal {tag} targets")
        self._observe_public()
        spec = self._choice_spec(call_to_action, options, tag)
        raw = self._entity.act(spec)
        if not isinstance(raw, str) or raw not in options:
            raise InvalidPlayerActionError(
                f"{raw!r} is not a valid {tag} target. Must be one of: {list(options)}"
            )
        return raw

    def _validate_vote(self, target_id: str) -> str:
        context: dict[str, Any] = {
            "player_id": self.player.id,
            "player": self.player,
            "game_state": self.game_state,
            "memory_manager": self.memory_manager,
        }
        result = cast_vote(
            {"target_player_id": target_id, "reasoning": "concordia-choice"},
            context,
        )
        if result.get("isError"):
            raise InvalidPlayerActionError(_tool_error_text(result))
        vote_result = context.get("vote_result")
        stored = vote_result.get("target") if isinstance(vote_result, dict) else None
        if not isinstance(stored, str) or stored != target_id:
            raise InvalidPlayerActionError(f"Vote {target_id!r} was not accepted")
        return stored

    def _validate_murder(self, victim_id: str) -> str:
        context: dict[str, Any] = {
            "player_id": self.player.id,
            "player": self.player,
            "game_state": self.game_state,
            "memory_manager": self.memory_manager,
        }
        result = choose_murder_victim(
            {"victim_player_id": victim_id, "reasoning": "concordia-choice"},
            context,
        )
        if result.get("isError"):
            raise InvalidPlayerActionError(_tool_error_text(result))
        murder_choice = context.get("murder_choice")
        stored = (
            murder_choice.get("victim") if isinstance(murder_choice, dict) else None
        )
        if not isinstance(stored, str) or stored != victim_id:
            raise InvalidPlayerActionError(f"Murder {victim_id!r} was not accepted")
        return stored

    def _cast_vote_sync(self) -> str:
        options = legal_vote_targets(self.game_state, self.player)
        raw = self._request_choice(
            call_to_action=(
                "It is Round Table. {name} must vote to banish exactly one "
                "living player. Reply with the player id only."
            ),
            options=options,
            tag="vote",
        )
        return self._validate_vote(raw)

    def _choose_murder_sync(self) -> str:
        options = legal_murder_targets(self.game_state, self.player)
        raw = self._request_choice(
            call_to_action=(
                "{name} must choose one living Faithful to murder. "
                "Reply with the player id only."
            ),
            options=options,
            tag="murder",
        )
        return self._validate_murder(raw)

    def _reflect_sync(self, events: Sequence[str]) -> None:
        # The legacy engine passes bare strings with no public/private label and
        # can include an unrevealed endgame role. Fail closed: cognition consumes
        # only the explicit role-safe projection until events carry visibility
        # metadata. Keep the parameter for protocol compatibility.
        del events
        self._observe_public()

    async def cast_vote_async(self) -> str:
        return await asyncio.to_thread(self._cast_vote_sync)

    async def choose_murder_victim_async(self) -> Optional[str]:
        if self.player.role.value != "traitor":
            return None
        try:
            return await asyncio.to_thread(self._choose_murder_sync)
        except Exception:
            # Match the existing PlayerAgentSDK contract: a failed cognition
            # call skips the murder rather than aborting the authoritative game.
            return None

    async def reflect_on_day_async(self, events: Sequence[str]) -> None:
        await asyncio.to_thread(self._reflect_sync, list(events))

    def get_state(self) -> dict:
        entity_state = None
        if hasattr(self._entity, "get_state"):
            entity_state = copy.deepcopy(self._entity.get_state())
        return {"entity": entity_state}

    def set_state(self, state: dict) -> None:
        if not isinstance(state, dict):
            return
        entity_state = state.get("entity")
        if entity_state is not None and hasattr(self._entity, "set_state"):
            self._entity.set_state(copy.deepcopy(entity_state))

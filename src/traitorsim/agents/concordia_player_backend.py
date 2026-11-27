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
import re
import sys
import time
from types import SimpleNamespace
from typing import Any, Callable, Iterable, List, Optional, Sequence

import numpy as np
from numpy.typing import NDArray

from ..core.config import GameConfig
from ..core.game_state import GameState, Player
from ..mcp.game_tools import cast_vote, choose_murder_victim, decide_pardon
from ..memory.memory_manager import MemoryManager
from ..world.bible import player_brief_for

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


def legal_murder_targets(
    game_state: GameState,
    player: Player,
    allowed_target_ids: Optional[Iterable[str]] = None,
) -> list[str]:
    """Living Faithfuls this Traitor may be offered, limited to the allowed set.

    Without an allowed set, a regular Traitor gets nothing while a Secret
    Traitor is concealed: the alive-Faithful list would expose her. An IE
    recruit who has not met the team yet gets nothing for the same reason.
    """
    if allowed_target_ids is not None:
        allowed = set(allowed_target_ids)
        return [p.id for p in game_state.alive_faithful if p.id in allowed]
    concealed = set(getattr(game_state, "concealed_traitor_ids", []) or [])
    if concealed and player.id not in concealed:
        return []
    if player.id in (getattr(game_state, "unmet_recruit_ids", None) or []):
        return []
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


# Attempt 1 is immediate. Each retry sleeps the next delay. Four calls max.
_SAMPLE_TEXT_RETRY_DELAYS: tuple[float, ...] = (0.5, 1.5, 3.0)
_MALFORMED_GEMINI_SAMPLE_TYPEERROR = "'NoneType' object is not subscriptable"


def _is_transient_provider_server_error(exc: BaseException) -> bool:
    """True for google.genai.errors.ServerError (5xx), including 503 UNAVAILABLE."""
    try:
        from google.genai.errors import ServerError as GenaiServerError
    except ImportError:
        GenaiServerError = None  # type: ignore[misc, assignment]
    if GenaiServerError is not None and isinstance(exc, GenaiServerError):
        return True
    cls = type(exc)
    return cls.__name__ == "ServerError" and "google.genai" in (cls.__module__ or "")


def _is_malformed_gemini_sample_typeerror(exc: BaseException) -> bool:
    """Match Concordia's missing TypeError on empty/malformed Gemini candidates.

    Concordia 2.4.0 GeminiModel.sample_text indexes
    ``sample.candidates[0].content.parts[0].text`` and catches
    ValueError/IndexError/AttributeError, converting them to an empty string.
    It does not catch TypeError. When ``candidates``, ``content``, or ``parts``
    is None, CPython raises ``TypeError: 'NoneType' object is not subscriptable``.
    That is the observed production crash.

    Classification is intentionally narrow: only that exact TypeError message,
    and only at this sample_text boundary (errors that escaped inner.sample_text).
    Other TypeErrors (unsupported operand, not callable, ...) have different
    messages and must not be retried.
    """
    return isinstance(exc, TypeError) and str(exc) == _MALFORMED_GEMINI_SAMPLE_TYPEERROR


def _is_retryable_sample_text_failure(exc: BaseException) -> bool:
    return _is_transient_provider_server_error(
        exc
    ) or _is_malformed_gemini_sample_typeerror(exc)


class SampleTextRetryWrapper:
    """Retry classified transient sample_text failures before Concordia leaves PRE_ACT.

    Retry state is local to each sample_text call so concurrent pre-act
    components cannot share or exhaust a budget. sample_choice is delegated
    unchanged and is never retried here.

    Concordia 2.4.0 GeminiModel.sample_text catches ValueError/IndexError/
    AttributeError while indexing sample.candidates[0].content.parts[0].text
    and returns the exact empty string. That empty result consumes one attempt
    and is retried with the next scheduled delay; a final empty result is
    returned as-is.

    Attempt 1 is immediate. Each retry sleeps the corresponding delay from
    an explicit immutable schedule. Exhaustion re-raises the underlying
    exception or returns the final empty string.
    """

    def __init__(
        self,
        inner: Any,
        *,
        retry_delays: Sequence[float] = _SAMPLE_TEXT_RETRY_DELAYS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._inner = inner
        self._retry_delays = tuple(retry_delays)
        self._sleep = sleep

    def sample_text(self, prompt: str, **kwargs: Any) -> str:
        delays = self._retry_delays
        delay_index = 0
        while True:
            try:
                result = self._inner.sample_text(prompt, **kwargs)
            except Exception as exc:
                if not _is_retryable_sample_text_failure(exc) or delay_index >= len(
                    delays
                ):
                    raise
                self._sleep(delays[delay_index])
                delay_index += 1
                continue
            # Exact "" only: Concordia's malformed-candidate catch, not
            # whitespace or other nonempty model text.
            if result != "" or delay_index >= len(delays):
                return result
            self._sleep(delays[delay_index])
            delay_index += 1

    def sample_choice(self, prompt: str, responses: Sequence[Any], **kwargs: Any):
        return self._inner.sample_choice(prompt, responses, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


_GEMINI_37_FLASH_MODEL_NAME = "gemini-3.7-flash"
_GEMINI_38_FLASH_MODEL_NAME = "gemini-3.8-flash"
_GEMINI_COMPATIBLE_MODEL_NAMES = frozenset(
    {
        _GEMINI_37_FLASH_MODEL_NAME,
        _GEMINI_38_FLASH_MODEL_NAME,
    }
)
_GEMINI_COMPATIBLE_THINKING_LEVEL = "LOW"
_GEMINI_COMPATIBLE_MAX_CHOICE_ATTEMPTS = 20
_GEMINI_COMPATIBLE_CHOICE_MAX_TOKENS = 256
_GEMINI_COMPATIBLE_DEFAULT_MAX_TOKENS = 5000
_GEMINI_COMPATIBLE_RESPONSE_MIME_TYPE = "text/plain"
_GEMINI_COMPATIBLE_SAFETY_SETTINGS = (
    ("HARM_CATEGORY_HARASSMENT", "BLOCK_MEDIUM_AND_ABOVE"),
    ("HARM_CATEGORY_HATE_SPEECH", "BLOCK_MEDIUM_AND_ABOVE"),
    ("HARM_CATEGORY_SEXUALLY_EXPLICIT", "BLOCK_MEDIUM_AND_ABOVE"),
    ("HARM_CATEGORY_DANGEROUS_CONTENT", "BLOCK_MEDIUM_AND_ABOVE"),
)


def _is_gemini_compatible_generate_content_model(model_name: str) -> bool:
    return model_name in _GEMINI_COMPATIBLE_MODEL_NAMES


def _extract_choice_response(sample: str) -> str | None:
    """Concordia 2.4.0 sampling.extract_choice_response, kept local for lazy imports."""
    if len(sample) == 1:
        return sample
    if len(sample) == 2:
        return sample[0]
    match = re.search(r"\(?(\w)\)", sample)
    return match.group(1) if match else None


def _truncate_at_delimiters(text: str, delimiters: Sequence[str]) -> str:
    truncated = text
    for delimiter in delimiters:
        truncated = truncated.split(delimiter, 1)[0]
    return truncated


def _thinking_level_value(types_module: Any) -> Any:
    enum = getattr(types_module, "ThinkingLevel", None)
    low = getattr(enum, "LOW", None) if enum is not None else None
    return low if low is not None else _GEMINI_COMPATIBLE_THINKING_LEVEL


def _try_construct(cls: Any, **kwargs: Any) -> Any | None:
    try:
        return cls(**kwargs)
    except TypeError:
        return None


def _build_gemini_compatible_thinking_config(types_module: Any) -> Any | None:
    config_cls = getattr(types_module, "ThinkingConfig", None)
    if config_cls is None:
        return None
    return _try_construct(
        config_cls, thinking_level=_thinking_level_value(types_module)
    )


def _build_gemini_compatible_safety_settings(types_module: Any) -> list[Any] | None:
    setting_cls = getattr(types_module, "SafetySetting", None)
    if setting_cls is None:
        return None
    settings: list[Any] = []
    for category, threshold in _GEMINI_COMPATIBLE_SAFETY_SETTINGS:
        setting = _try_construct(setting_cls, category=category, threshold=threshold)
        if setting is None:
            return None
        settings.append(setting)
    return settings


def _build_gemini_compatible_generate_config(
    types_module: Any,
    *,
    max_tokens: int,
    terminators: Sequence[str],
    seed: int | None,
) -> Any:
    """Build a post-3.6 Gemini GenerateContentConfig without legacy sampling fields.

    Official contract: omit temperature, top_p, top_k, and candidate_count;
    use thinking_level LOW/MEDIUM/HIGH.
    """
    fields: dict[str, Any] = {
        "max_output_tokens": max_tokens,
        "stop_sequences": list(terminators),
        "response_mime_type": _GEMINI_COMPATIBLE_RESPONSE_MIME_TYPE,
    }
    thinking_config = _build_gemini_compatible_thinking_config(types_module)
    if thinking_config is not None:
        fields["thinking_config"] = thinking_config
    safety_settings = _build_gemini_compatible_safety_settings(types_module)
    if safety_settings is not None:
        fields["safety_settings"] = safety_settings
    if seed is not None:
        fields["seed"] = seed
    config_cls = getattr(types_module, "GenerateContentConfig", None)
    if config_cls is None:
        return fields
    constructed = _try_construct(config_cls, **fields)
    if constructed is not None:
        return constructed
    for key in ("thinking_config", "seed", "safety_settings"):
        if key not in fields:
            continue
        narrowed = {name: value for name, value in fields.items() if name != key}
        constructed = _try_construct(config_cls, **narrowed)
        if constructed is not None:
            return constructed
    return config_cls(**fields)


class GeminiCompatibleLanguageModel:
    """Concordia LanguageModel duck-type for post-3.6 Gemini Flash IDs.

    Concordia 2.4.0 GeminiModel always sends temperature/top_p/top_k and
    candidate_count=1. gemini-3.7-flash and gemini-3.8-flash reject that
    request shape. This adapter calls google-genai generate_content with
    the compatible contract and keeps sample_choice on the same
    sample_text path.
    """

    def __init__(
        self,
        model_name: str,
        api_key: str | None = None,
        *,
        client: Any = None,
        types_module: Any = None,
    ) -> None:
        self.model_name = model_name
        self.api_key = api_key
        self._model_name = model_name
        self._client = client
        self._types = types_module
        if self._client is None or self._types is None:
            self._ensure_genai_runtime()

    def _ensure_genai_runtime(self) -> None:
        if self._types is None:
            from google.genai import types as genai_types

            self._types = genai_types
        if self._client is None:
            from google import genai

            api_key = self.api_key or os.environ.get("GEMINI_API_KEY")
            if not api_key:
                raise ValueError(
                    "GEMINI_API_KEY not found. Please provide it via the api_key "
                    "parameter or set the GEMINI_API_KEY environment variable."
                )
            self.api_key = api_key
            self._client = genai.Client(api_key=api_key)

    def sample_text(
        self,
        prompt: str,
        *,
        max_tokens: int = _GEMINI_COMPATIBLE_DEFAULT_MAX_TOKENS,
        terminators: Sequence[str] = (),
        temperature: float = 1.0,
        top_p: float = 0.95,
        top_k: int = 64,
        timeout: float = 60.0,
        seed: int | None = None,
        **unused: Any,
    ) -> str:
        del temperature, top_p, top_k, timeout, unused
        config = _build_gemini_compatible_generate_config(
            self._types,
            max_tokens=max_tokens,
            terminators=terminators,
            seed=seed,
        )
        sample = self._client.models.generate_content(
            model=self._model_name,
            contents=prompt,
            config=config,
        )
        text = getattr(sample, "text", None)
        if not isinstance(text, str):
            text = ""
        return _truncate_at_delimiters(text, terminators)

    def sample_choice(
        self,
        prompt: str,
        responses: Sequence[Any],
        *,
        seed: int | None = None,
        **unused: Any,
    ) -> tuple[int, Any, dict[str, Any]]:
        del unused
        options = list(responses)
        sample = ""
        answer: str | None = ""
        question = (
            "The following is a multiple choice question. Respond "
            "with one of the possible choices, such as (a) or (b). "
            f"Do not include reasoning.\n{prompt}"
        )
        for _attempt in range(_GEMINI_COMPATIBLE_MAX_CHOICE_ATTEMPTS):
            sample = self.sample_text(
                question,
                max_tokens=_GEMINI_COMPATIBLE_CHOICE_MAX_TOKENS,
                seed=seed,
            )
            answer = _extract_choice_response(sample)
            try:
                idx = options.index(answer)
            except ValueError:
                continue
            return idx, options[idx], {}
        message = (
            f"Too many multiple choice attempts.\nLast attempt: {sample}, "
            f"extracted: {answer}"
        )
        try:
            from concordia.language_model import language_model as concordia_lm
        except ImportError:
            raise RuntimeError(message) from None
        raise concordia_lm.InvalidResponseError(message)


def build_gemini_language_model(
    config: GameConfig,
    model_cls=None,
    *,
    client: Any = None,
    types_module: Any = None,
):
    """Construct a Concordia Gemini wrapper from existing config. No model call."""
    api_key = config.gemini_api_key or os.environ.get("GEMINI_API_KEY")
    if model_cls is not None:
        inner = model_cls(model_name=config.gemini_model, api_key=api_key)
    elif _is_gemini_compatible_generate_content_model(config.gemini_model):
        inner = GeminiCompatibleLanguageModel(
            model_name=config.gemini_model,
            api_key=api_key,
            client=client,
            types_module=types_module,
        )
    else:
        ensure_concordia_runtime()
        from concordia.contrib.language_models.google.gemini_model import (
            GeminiModel,
        )

        inner = GeminiModel(model_name=config.gemini_model, api_key=api_key)
    return SampleTextRetryWrapper(inner)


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
        self.tool_context: dict[str, Any] = {}
        self._language_model = language_model
        self._embedder = embedder or deterministic_local_embedder
        self._entity = entity
        if self._entity is None:
            self._entity = self._build_entity()
        # Role-safe season briefing (public rules, lore, own persona); built
        # from the ruleset and shipped lore, never from game state.
        self._entity.observe(player_brief_for(self.config, self.player))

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
            "active_ballot_round": self.tool_context.get("active_ballot_round"),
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
            "allowed_murder_target_ids": self.tool_context.get(
                "allowed_murder_target_ids"
            ),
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
        options = legal_murder_targets(
            self.game_state,
            self.player,
            self.tool_context.get("allowed_murder_target_ids"),
        )
        if self.tool_context.get("conclave_purpose") == "recruitment":
            call_to_action = (
                "{name} must nominate one living Faithful for the Traitors to "
                "try to recruit tonight. Reply with the player id only."
            )
        else:
            call_to_action = (
                "{name} must choose one living Faithful to murder. "
                "Reply with the player id only."
            )
        # Earlier proposals in this conclave, targets only: no proposer,
        # reasoning or status reaches the prompt.
        prior_targets = [
            proposal["target_id"]
            for proposal in self.tool_context.get("prior_murder_proposals") or []
            if isinstance(proposal, dict) and isinstance(proposal.get("target_id"), str)
        ]
        if prior_targets:
            names = []
            for target_id in prior_targets:
                target = self.game_state.get_player(target_id)
                names.append(
                    f"{target.name} ({target_id})" if target is not None else target_id
                )
            call_to_action += " Earlier team proposals tonight: " + ", ".join(names) + "."
        raw = self._request_choice(
            call_to_action=call_to_action,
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

    async def choose_murder_victim_async(
        self,
        allowed_target_ids: Optional[Iterable[str]] = None,
        prior_proposals: Optional[List[dict]] = None,
    ) -> Optional[str]:
        """Same contract as PlayerAgentSDK: options are limited to the allowed set."""
        if self.player.role.value != "traitor":
            return None
        self.tool_context["allowed_murder_target_ids"] = (
            None if allowed_target_ids is None else set(allowed_target_ids)
        )
        self.tool_context["prior_murder_proposals"] = list(prior_proposals or [])
        try:
            return await asyncio.to_thread(self._choose_murder_sync)
        except Exception:
            # Match the existing PlayerAgentSDK contract: a failed cognition
            # call skips the murder rather than aborting the authoritative game.
            return None
        finally:
            self.tool_context.pop("allowed_murder_target_ids", None)
            self.tool_context.pop("prior_murder_proposals", None)

    def _decide_pardon_sync(self, day: int, banished_player_id: str) -> bool:
        banished = self.game_state.get_player(banished_player_id)
        name = banished.name if banished is not None else banished_player_id
        raw = self._request_choice(
            call_to_action=(
                f"The Round Table vote has fallen on {name}. {{name}} holds the "
                "single pardon, usable only now. Reply 'pardon' to undo this "
                "banishment or 'let_stand' to let it stand."
            ),
            options=("pardon", "let_stand"),
            tag="pardon",
        )
        context: dict[str, Any] = {
            "player_id": self.player.id,
            "player": self.player,
            "game_state": self.game_state,
            "active_pardon_offer": self.tool_context.get("active_pardon_offer"),
        }
        result = decide_pardon(
            {
                "day": day,
                "banished_player_id": banished_player_id,
                "decision": raw == "pardon",
                "reasoning": "concordia-choice",
            },
            context,
        )
        if result.get("isError"):
            raise InvalidPlayerActionError(_tool_error_text(result))
        return context["pardon_decision_result"]["decision"]

    async def decide_pardon_async(
        self, *, day: int, banished_player_id: str
    ) -> Optional[bool]:
        """Answer the engine's pardon offer; None lets the banishment stand."""
        offer = self.tool_context.get("active_pardon_offer")
        if offer != {"day": day, "banished_player_id": banished_player_id}:
            return None
        try:
            return await asyncio.to_thread(
                self._decide_pardon_sync, day, banished_player_id
            )
        except Exception:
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

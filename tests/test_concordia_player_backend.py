"""Focused tests for the opt-in Concordia player-backend pilot."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix


def _player(player_id: str, name: str, role: Role, alive: bool = True) -> Player:
    return Player(id=player_id, name=name, role=role, alive=alive)


def _four_player_state() -> GameState:
    """Alice/Bob traitors, Cara/Dan faithful. Roles must not leak into public obs."""
    state = GameState()
    state.day = 3
    state.phase = GamePhase.ROUNDTABLE
    state.prize_pot = 12000.0
    state.players = [
        _player("player_00", "Alice", Role.TRAITOR),
        _player("player_01", "Bob", Role.TRAITOR),
        _player("player_02", "Cara", Role.FAITHFUL),
        _player("player_03", "Dan", Role.FAITHFUL),
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    state.last_murder_victim = "player_99"
    state.banished_players = ["player_98"]
    state.events = [
        {
            "day": 2,
            "phase": "mission",
            "type": "MISSION_COMPLETE",
            "actor": None,
            "target": None,
            "narrative": "The group completed the mission.",
            "data": {"hidden_role": "faithful"},
        },
        {
            "day": 2,
            "phase": "turret",
            "type": "MURDER",
            "actor": "player_00",
            "target": "player_99",
            "narrative": "Alice chose the murder victim.",
            "data": {"victim_role": "faithful"},
        },
        {
            "day": 2,
            "phase": "roundtable",
            "type": "RECRUITMENT",
            "actor": "player_00",
            "target": "player_02",
            "narrative": "Cara accepted recruitment and became a Traitor!",
            "data": {"accepted": True},
        },
    ]
    return state


class FakeConcordiaEntity:
    """Stand-in entity used on base Python without importing Concordia."""

    def __init__(self, name: str = "Alice"):
        self.name = name
        self.observations: list[str] = []
        self.action_specs: list[object] = []
        self.next_action = "player_02"
        self._state = {"notes": ["initial"]}

    def observe(self, observation: str) -> None:
        self.observations.append(observation)

    def act(self, action_spec=None) -> str:
        self.action_specs.append(action_spec)
        return self.next_action

    def get_state(self):
        return {
            "notes": list(self._state["notes"]),
            "observations": list(self.observations),
        }

    def set_state(self, state) -> None:
        self._state = {"notes": list(state.get("notes", []))}
        self.observations = list(state.get("observations", []))


class DeterministicLanguageModel:
    """Offline Concordia LanguageModel: no network, deterministic choices."""

    def __init__(self, preferred_choice: str | None = None):
        self.preferred_choice = preferred_choice
        self.sample_text_prompts: list[str] = []
        self.sample_choice_prompts: list[str] = []

    def sample_text(self, prompt: str, **kwargs) -> str:
        self.sample_text_prompts.append(prompt)
        return "I will choose the best legal option from the provided list."

    def sample_choice(self, prompt: str, responses, **kwargs):
        self.sample_choice_prompts.append(prompt)
        responses = list(responses)
        if self.preferred_choice is not None:
            if self.preferred_choice in responses:
                idx = responses.index(self.preferred_choice)
                return idx, responses[idx], {}
            match = re.search(
                r"\(([a-zA-Z])\)\s+" + re.escape(self.preferred_choice) + r"\b",
                prompt,
            )
            if match and match.group(1) in responses:
                letter = match.group(1)
                idx = responses.index(letter)
                return idx, responses[idx], {}
        return 0, responses[0], {}


def _deterministic_embedder(text: str) -> np.ndarray:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    values = np.frombuffer(digest, dtype=np.uint8).astype(np.float64)
    vec = np.resize(values, 8)
    norm = np.linalg.norm(vec)
    return vec / (norm or 1.0)


def _backend_with_fake(entity: FakeConcordiaEntity, observer_index: int = 0):
    from src.traitorsim.agents.concordia_player_backend import ConcordiaPlayerBackend

    state = _four_player_state()
    player = state.players[observer_index]
    config = GameConfig(agent_backend="concordia", personality_generation="random")
    return ConcordiaPlayerBackend(
        player=player,
        game_state=state,
        memory_manager=None,
        config=config,
        entity=entity,
    )


def test_default_agent_backend_is_claude_sdk():
    assert GameConfig().agent_backend == "claude_sdk"


def test_default_gemini_model_is_38_flash():
    from src.traitorsim.core.config import DEFAULT_GEMINI_MODEL

    assert DEFAULT_GEMINI_MODEL == "gemini-3.8-flash"
    assert GameConfig().gemini_model == "gemini-3.8-flash"


def test_unknown_backend_fails_before_player_mutation():
    from src.traitorsim.agents.player_backend import UnknownAgentBackendError

    sentinel = _player("sentinel", "Sentinel", Role.FAITHFUL)
    config = GameConfig(
        total_players=3,
        num_traitors=1,
        personality_generation="random",
        agent_backend="not_a_real_backend",
        enable_event_log=False,
    )
    engine = GameEngineAsync(config)
    engine.game_state.players = [sentinel]

    with pytest.raises(
        (UnknownAgentBackendError, ValueError), match="not_a_real_backend"
    ):
        engine._initialize_players()

    assert engine.game_state.players == [sentinel]
    assert engine.player_agents == {}
    assert engine.game_state.trust_matrix is None


def test_engine_default_still_builds_player_agent_sdk():
    config = GameConfig(
        total_players=3,
        num_traitors=1,
        personality_generation="random",
        enable_event_log=False,
    )
    assert config.agent_backend == "claude_sdk"
    engine = GameEngineAsync(config)
    engine._initialize_players()

    assert len(engine.player_agents) == 3
    for agent in engine.player_agents.values():
        assert isinstance(agent, PlayerAgentSDK)
        assert agent.player is not None
        assert agent.memory_manager is not None
        assert hasattr(agent, "cast_vote_async")
        assert hasattr(agent, "choose_murder_victim_async")
        assert hasattr(agent, "reflect_on_day_async")


def test_factory_claude_sdk_backend_matches_player_agent_sdk():
    from src.traitorsim.agents.player_backend import create_player_backend

    state = _four_player_state()
    player = state.players[2]
    config = GameConfig(agent_backend="claude_sdk")
    agent = create_player_backend(player, state, memory_manager=None, config=config)
    assert isinstance(agent, PlayerAgentSDK)
    assert agent.player is player


def test_player_backend_modules_import_without_concordia():
    import src.traitorsim.agents.concordia_player_backend as concordia_backend
    import src.traitorsim.agents.player_backend as player_backend

    assert player_backend.create_player_backend is not None
    assert concordia_backend.project_public_observation is not None
    assert "concordia" not in sys.modules or sys.version_info >= (3, 12)


def test_missing_concordia_runtime_fails_before_player_mutation(monkeypatch):
    from src.traitorsim.agents.concordia_player_backend import ConcordiaUnavailableError
    from src.traitorsim.agents import player_backend as pb

    def boom() -> None:
        raise ConcordiaUnavailableError(
            "Concordia backend requires Python >=3.12 and the optional extra "
            "`pip install 'traitorsim[concordia]'`."
        )

    monkeypatch.setattr(pb, "ensure_concordia_runtime", boom)

    sentinel = _player("sentinel", "Sentinel", Role.FAITHFUL)
    config = GameConfig(
        total_players=3,
        num_traitors=1,
        personality_generation="random",
        agent_backend="concordia",
        enable_event_log=False,
    )
    engine = GameEngineAsync(config)
    engine.game_state.players = [sentinel]
    with pytest.raises(ConcordiaUnavailableError, match="optional extra|3.12"):
        engine._initialize_players()
    assert engine.game_state.players == [sentinel]


def test_public_observation_is_role_safe_and_not_wholesale_state():
    from src.traitorsim.agents.concordia_player_backend import (
        project_public_observation,
    )

    state = _four_player_state()
    observer = state.players[2]  # Cara, Faithful
    rendered = project_public_observation(state, observer)
    payload = json.loads(rendered)

    assert payload["day"] == 3
    assert payload["phase"] == GamePhase.ROUNDTABLE.value
    assert payload["prize_pot"] == 12000.0
    assert payload["alive_players"] == [
        {"id": "player_00", "name": "Alice"},
        {"id": "player_01", "name": "Bob"},
        {"id": "player_02", "name": "Cara"},
        {"id": "player_03", "name": "Dan"},
    ]
    assert "public_events" in payload
    assert [event["type"] for event in payload["public_events"]] == ["MISSION_COMPLETE"]
    lowered = rendered.lower()
    assert "traitor" not in lowered
    assert "faithful" not in lowered
    assert "trust_matrix" not in lowered
    assert "hidden_role" not in lowered
    for player in state.players:
        assert player.role.value not in lowered


def _open_ballot(backend):
    """Mirror the engine-injected ordinary ballot the MCP vote tool requires."""
    others = sorted(
        player.id
        for player in backend.game_state.alive_players
        if player.id != backend.player.id
    )
    backend.tool_context["active_ballot_round"] = {
        "round_id": "ordinary",
        "stable_round_id": f"roundtable-day-{backend.game_state.day}-ordinary",
        "eligible": True,
        "allowed_target_ids": others,
    }


def test_vote_exposes_only_legal_targets_and_reuses_mcp_validation():
    from src.traitorsim.mcp.game_tools import cast_vote

    entity = FakeConcordiaEntity(name="Alice")
    entity.next_action = "player_03"
    backend = _backend_with_fake(entity, observer_index=0)
    _open_ballot(backend)
    snapshot = [p.alive for p in backend.game_state.players]

    target = asyncio.run(backend.cast_vote_async())
    assert target == "player_03"

    spec = entity.action_specs[-1]
    options = tuple(spec.options)
    assert "player_00" not in options
    assert set(options) == {"player_01", "player_02", "player_03"}

    context = {
        "player_id": backend.player.id,
        "player": backend.player,
        "game_state": backend.game_state,
        "active_ballot_round": backend.tool_context["active_ballot_round"],
    }
    result = cast_vote({"target_player_id": target, "reasoning": "recheck"}, context)
    assert not result.get("isError")
    assert [p.alive for p in backend.game_state.players] == snapshot


def test_invalid_vote_output_fails_closed():
    from src.traitorsim.agents.concordia_player_backend import InvalidPlayerActionError

    entity = FakeConcordiaEntity(name="Alice")
    entity.next_action = "player_99"
    backend = _backend_with_fake(entity, observer_index=0)
    snapshot = [p.alive for p in backend.game_state.players]

    with pytest.raises(InvalidPlayerActionError, match="player_99"):
        asyncio.run(backend.cast_vote_async())
    assert [p.alive for p in backend.game_state.players] == snapshot
    assert backend.game_state.vote_history == []


def test_murder_is_limited_to_alive_faithful_and_validated():
    from src.traitorsim.mcp.game_tools import choose_murder_victim

    entity = FakeConcordiaEntity(name="Alice")
    entity.next_action = "player_02"
    backend = _backend_with_fake(entity, observer_index=0)

    victim = asyncio.run(backend.choose_murder_victim_async())
    assert victim == "player_02"
    spec = entity.action_specs[-1]
    assert set(spec.options) == {"player_02", "player_03"}
    assert "player_00" not in spec.options
    assert "player_01" not in spec.options

    context = {
        "player": backend.player,
        "player_id": backend.player.id,
        "game_state": backend.game_state,
    }
    result = choose_murder_victim(
        {"victim_player_id": victim, "reasoning": "recheck"}, context
    )
    assert not result.get("isError")
    assert all(p.alive for p in backend.game_state.players)


def test_invalid_murder_output_fails_closed():
    entity = FakeConcordiaEntity(name="Alice")
    entity.next_action = "player_01"  # fellow Traitor
    backend = _backend_with_fake(entity, observer_index=0)

    assert asyncio.run(backend.choose_murder_victim_async()) is None
    assert all(p.alive for p in backend.game_state.players)


def test_murder_with_no_faithful_targets_fails_closed():
    entity = FakeConcordiaEntity(name="Alice")
    backend = _backend_with_fake(entity, observer_index=0)
    for player in backend.game_state.players:
        if player.role == Role.FAITHFUL:
            player.alive = False

    assert asyncio.run(backend.choose_murder_victim_async()) is None
    assert entity.action_specs == []


def test_faithful_cannot_murder():
    entity = FakeConcordiaEntity(name="Cara")
    entity.next_action = "player_00"
    backend = _backend_with_fake(entity, observer_index=2)
    assert asyncio.run(backend.choose_murder_victim_async()) is None
    assert entity.action_specs == []


def test_reflection_updates_cognition_only_from_public_projection():
    entity = FakeConcordiaEntity(name="Cara")
    backend = _backend_with_fake(entity, observer_index=2)
    matrix_before = backend.game_state.trust_matrix.matrix.copy()
    alive_before = [p.alive for p in backend.game_state.players]
    # Engine reflection strings are not labelled public/private. In endgame the
    # existing engine can include this exact hidden-role shape, so the backend
    # must fail closed and rely on the explicit public projection instead.
    untrusted_events = ["Morgan was banished", "They were a TRAITOR"]

    asyncio.run(backend.reflect_on_day_async(untrusted_events))

    assert entity.observations
    rendered = "\n".join(entity.observations)
    assert '"day": 3' in rendered
    assert "Morgan was banished" not in rendered
    assert "They were a TRAITOR" not in rendered
    assert np.array_equal(backend.game_state.trust_matrix.matrix, matrix_before)
    assert [p.alive for p in backend.game_state.players] == alive_before
    assert backend.game_state.prize_pot == 12000.0


def test_checkpoint_round_trip_is_backend_local():
    entity = FakeConcordiaEntity(name="Alice")
    backend = _backend_with_fake(entity, observer_index=0)
    entity.observe("public morning")
    entity._state["notes"] = ["remembered Cara's vote"]

    snapshot = backend.get_state()
    entity.observations = []
    entity._state = {"notes": []}
    backend.set_state(snapshot)

    assert "public morning" in entity.observations
    assert "remembered Cara's vote" in entity._state["notes"]
    # Restoring cognition must not rewrite authoritative game state.
    assert backend.game_state.players[0].role == Role.TRAITOR
    assert backend.game_state.prize_pot == 12000.0


def test_checkpoint_snapshot_does_not_alias_live_entity_state():
    class AliasingEntity(FakeConcordiaEntity):
        def get_state(self):
            return self._state

        def set_state(self, state) -> None:
            self._state = state

    entity = AliasingEntity(name="Alice")
    entity._state = {"notes": ["live"]}
    backend = _backend_with_fake(entity, observer_index=0)

    snapshot = backend.get_state()
    snapshot["entity"]["notes"].append("snapshot-only")
    assert entity._state["notes"] == ["live"]

    backend.set_state(snapshot)
    snapshot["entity"]["notes"].append("after-restore")
    assert entity._state["notes"] == ["live", "snapshot-only"]


def test_sync_concordia_work_is_offloaded_from_event_loop(monkeypatch):
    from src.traitorsim.agents import concordia_player_backend as cpb

    seen = []

    async def fake_to_thread(fn, /, *args, **kwargs):
        seen.append(fn)
        return fn(*args, **kwargs)

    monkeypatch.setattr(cpb.asyncio, "to_thread", fake_to_thread)
    entity = FakeConcordiaEntity(name="Alice")
    entity.next_action = "player_02"
    backend = _backend_with_fake(entity, observer_index=0)
    _open_ballot(backend)
    assert asyncio.run(backend.cast_vote_async()) == "player_02"
    assert seen


def test_build_gemini_language_model_does_not_sample():
    from src.traitorsim.agents.concordia_player_backend import (
        build_gemini_language_model,
    )

    class FakeGemini:
        def __init__(self, model_name: str, api_key=None, **kwargs):
            self.model_name = model_name
            self.api_key = api_key

        def sample_text(self, *args, **kwargs):
            raise AssertionError("construction must not call the model")

        def sample_choice(self, *args, **kwargs):
            raise AssertionError("construction must not call the model")

    config = GameConfig(
        gemini_model="gemini-test-model",
        gemini_api_key="not-a-live-key",
        agent_backend="concordia",
    )
    model = build_gemini_language_model(config, model_cls=FakeGemini)
    assert model.model_name == "gemini-test-model"
    assert model.api_key == "not-a-live-key"


def test_pyproject_concordia_extra_is_optional_and_version_gated():
    import tomllib
    from pathlib import Path

    data = tomllib.loads(Path("pyproject.toml").read_text())
    extra = data["project"]["optional-dependencies"]["concordia"]
    joined = " ".join(extra)
    assert "gdm-concordia==2.4.0" in joined
    assert "python_version" in joined
    assert "3.12" in joined
    assert data["project"]["requires-python"] == ">=3.10"


def _concordia_integration_reason() -> str | None:
    if sys.version_info < (3, 12):
        return "Concordia 2.4.0 requires Python >=3.12"
    try:
        import concordia  # noqa: F401
    except ImportError:
        return "optional gdm-concordia extra is not installed"
    return None


@pytest.mark.skipif(
    _concordia_integration_reason() is not None,
    reason=_concordia_integration_reason() or "Concordia integration",
)
def test_real_concordia_entity_vote_from_legal_targets():
    from concordia.associative_memory import basic_associative_memory
    from concordia.prefabs.entity import rational as rational_prefab

    from src.traitorsim.agents.concordia_player_backend import (
        ConcordiaPlayerBackend,
        project_public_observation,
    )

    state = _four_player_state()
    player = state.players[2]
    model = DeterministicLanguageModel(preferred_choice="player_00")
    memory_bank = basic_associative_memory.AssociativeMemoryBank(
        sentence_embedder=_deterministic_embedder
    )
    entity = rational_prefab.Entity(
        params={
            "name": player.name,
            "goal": "Win as a Faithful by banishing Traitors.",
            "randomize_choices": False,
            "prefix_entity_name": False,
        }
    ).build(model=model, memory_bank=memory_bank)

    backend = ConcordiaPlayerBackend(
        player=player,
        game_state=state,
        memory_manager=None,
        config=GameConfig(agent_backend="concordia"),
        entity=entity,
        language_model=model,
        embedder=_deterministic_embedder,
    )
    target = asyncio.run(backend.cast_vote_async())
    assert target == "player_00"
    legal = {p.id for p in state.alive_players if p.id != player.id}
    assert target in legal
    rendered = project_public_observation(state, player)
    assert "traitor" not in rendered.lower()


@pytest.mark.skipif(
    _concordia_integration_reason() is not None,
    reason=_concordia_integration_reason() or "Concordia integration",
)
def test_real_concordia_entity_murder_reflection_and_checkpoint():
    from concordia.associative_memory import basic_associative_memory
    from concordia.prefabs.entity import rational as rational_prefab

    from src.traitorsim.agents.concordia_player_backend import ConcordiaPlayerBackend

    state = _four_player_state()
    player = state.players[0]
    model = DeterministicLanguageModel(preferred_choice="player_03")
    memory_bank = basic_associative_memory.AssociativeMemoryBank(
        sentence_embedder=_deterministic_embedder
    )
    entity = rational_prefab.Entity(
        params={
            "name": player.name,
            "goal": "Survive as a Traitor without revealing your role.",
            "randomize_choices": False,
            "prefix_entity_name": False,
        }
    ).build(model=model, memory_bank=memory_bank)

    backend = ConcordiaPlayerBackend(
        player=player,
        game_state=state,
        memory_manager=None,
        config=GameConfig(agent_backend="concordia"),
        entity=entity,
        language_model=model,
        embedder=_deterministic_embedder,
    )

    victim = asyncio.run(backend.choose_murder_victim_async())
    assert victim == "player_03"
    matrix_before = state.trust_matrix.matrix.copy()
    asyncio.run(backend.reflect_on_day_async(["A quiet day at the castle."]))
    assert np.array_equal(state.trust_matrix.matrix, matrix_before)

    snap = backend.get_state()
    assert snap.get("entity")
    assert snap["entity"]["act_component"]["randomize_choices"] is False
    modified = copy.deepcopy(snap)
    modified["entity"]["act_component"]["randomize_choices"] = True

    # A caller-owned snapshot cannot mutate the live entity until set_state.
    assert backend.get_state()["entity"]["act_component"]["randomize_choices"] is False
    backend.set_state(modified)
    restored = backend.get_state()
    assert restored.get("entity")
    assert restored["entity"]["act_component"]["randomize_choices"] is True
    modified["entity"]["act_component"]["randomize_choices"] = False
    assert backend.get_state()["entity"]["act_component"]["randomize_choices"] is True
    assert all(p.alive for p in state.players)
    assert state.players[0].role == Role.TRAITOR


def _gemini_server_unavailable():
    """Reproduce google.genai.errors.ServerError: 503 UNAVAILABLE without a network."""
    try:
        from google.genai.errors import ServerError
    except ImportError:

        class ServerError(Exception):
            def __init__(self, code, details):
                self.code = code
                self.status = details.get("status") or details.get("error", {}).get(
                    "status"
                )
                super().__init__(f"{self.code} {self.status}. {details}")

        ServerError.__module__ = "google.genai.errors"
        ServerError.__name__ = "ServerError"
        ServerError.__qualname__ = "ServerError"
    return ServerError(
        503,
        {
            "error": {
                "code": 503,
                "message": "The service is currently unavailable.",
                "status": "UNAVAILABLE",
            }
        },
    )


def _gemini_client_error():
    try:
        from google.genai.errors import ClientError
    except ImportError:

        class ClientError(Exception):
            def __init__(self, code, details):
                self.code = code
                self.status = details.get("status") or details.get("error", {}).get(
                    "status"
                )
                super().__init__(f"{self.code} {self.status}. {details}")

        ClientError.__module__ = "google.genai.errors"
        ClientError.__name__ = "ClientError"
        ClientError.__qualname__ = "ClientError"
    return ClientError(
        400,
        {
            "error": {
                "code": 400,
                "message": "bad request",
                "status": "INVALID_ARGUMENT",
            }
        },
    )


def _malformed_gemini_sample_typeerror() -> TypeError:
    """Same crash Concordia GeminiModel.sample_text hits when candidates is None."""
    sample = type("Sample", (), {"candidates": None})()
    try:
        return sample.candidates[0].content.parts[0].text
    except TypeError as exc:
        assert str(exc) == "'NoneType' object is not subscriptable"
        return exc


class _FlakySampleTextModel:
    def __init__(self, failures):
        self.failures = list(failures)
        self.sample_text_calls: list[tuple[str, dict]] = []
        self.sample_choice_calls: list[tuple[str, list, dict]] = []

    def sample_text(self, prompt: str, **kwargs) -> str:
        self.sample_text_calls.append((prompt, dict(kwargs)))
        if self.failures:
            raise self.failures.pop(0)
        return f"ok:{prompt}"

    def sample_choice(self, prompt: str, responses, **kwargs):
        self.sample_choice_calls.append((prompt, list(responses), dict(kwargs)))
        if self.failures:
            raise self.failures.pop(0)
        return 0, next(iter(responses)), {}


def _retry_wrapper(inner, **kwargs):
    from src.traitorsim.agents.concordia_player_backend import SampleTextRetryWrapper

    kwargs.setdefault("sleep", lambda _seconds: None)
    return SampleTextRetryWrapper(inner, **kwargs)


# Attempt 1 is immediate. Each retry sleeps the next delay. Four calls max.
_EXPECTED_SAMPLE_TEXT_RETRY_DELAYS = (0.5, 1.5, 3.0)


def test_sample_text_retries_transient_server_unavailable_once():
    inner = _FlakySampleTextModel([_gemini_server_unavailable()])
    model = _retry_wrapper(inner)
    assert model.sample_text("situation", temperature=0.2, max_tokens=16) == (
        "ok:situation"
    )
    assert len(inner.sample_text_calls) == 2
    assert inner.sample_text_calls[0] == (
        "situation",
        {"temperature": 0.2, "max_tokens": 16},
    )
    assert inner.sample_text_calls[1] == inner.sample_text_calls[0]


def test_sample_text_default_retry_schedule_is_explicit_immutable_delays():
    import src.traitorsim.agents.concordia_player_backend as backend

    delays = getattr(backend, "_SAMPLE_TEXT_RETRY_DELAYS", None)
    assert delays == _EXPECTED_SAMPLE_TEXT_RETRY_DELAYS
    assert type(delays) is tuple
    with pytest.raises(TypeError):
        delays[0] = 99.0  # type: ignore[index]


def test_sample_text_recovers_after_two_consecutive_server_unavailable():
    """r8: two 503s exhausted max_attempts=2 with a 0.1s delay."""
    inner = _FlakySampleTextModel(
        [_gemini_server_unavailable(), _gemini_server_unavailable()]
    )
    slept: list[float] = []
    model = _retry_wrapper(inner, sleep=slept.append)
    assert model.sample_text("pre-act", max_tokens=16) == "ok:pre-act"
    assert len(inner.sample_text_calls) == 3
    assert slept == list(_EXPECTED_SAMPLE_TEXT_RETRY_DELAYS[:2])


def test_sample_text_retries_malformed_none_candidate_typeerror_once():
    inner = _FlakySampleTextModel([_malformed_gemini_sample_typeerror()])
    model = _retry_wrapper(inner)
    assert model.sample_text("options", top_p=0.9) == "ok:options"
    assert len(inner.sample_text_calls) == 2


def test_sample_text_retries_empty_concordia_gemini_response_once():
    class EmptyThenValidModel:
        def __init__(self):
            self.calls = 0

        def sample_text(self, prompt: str, **kwargs) -> str:
            self.calls += 1
            return "" if self.calls == 1 else f"ok:{prompt}"

        def sample_choice(self, *args, **kwargs):
            raise AssertionError("sample_choice should not run")

    inner = EmptyThenValidModel()
    model = _retry_wrapper(inner)
    assert model.sample_text("empty-response", max_tokens=16) == "ok:empty-response"
    assert inner.calls == 2


def test_sample_text_exhausted_empty_returns_empty():
    class AlwaysEmptyModel:
        def __init__(self):
            self.calls = 0
            self.kwargs: list[dict] = []

        def sample_text(self, prompt: str, **kwargs) -> str:
            self.calls += 1
            self.kwargs.append(dict(kwargs))
            return ""

        def sample_choice(self, *args, **kwargs):
            raise AssertionError("sample_choice should not run")

    inner = AlwaysEmptyModel()
    slept: list[float] = []
    model = _retry_wrapper(inner, sleep=slept.append)
    assert model.sample_text("still-empty", max_tokens=8) == ""
    assert inner.calls == len(_EXPECTED_SAMPLE_TEXT_RETRY_DELAYS) + 1
    assert inner.kwargs == [{"max_tokens": 8}] * inner.calls
    assert slept == list(_EXPECTED_SAMPLE_TEXT_RETRY_DELAYS)


def test_sample_text_does_not_retry_whitespace_only_text():
    class WhitespaceThenValidModel:
        def __init__(self):
            self.calls = 0

        def sample_text(self, prompt: str, **kwargs) -> str:
            self.calls += 1
            return " " if self.calls == 1 else f"ok:{prompt}"

        def sample_choice(self, *args, **kwargs):
            raise AssertionError("sample_choice should not run")

    inner = WhitespaceThenValidModel()
    model = _retry_wrapper(inner)
    assert model.sample_text("space") == " "
    assert inner.calls == 1


def test_sample_text_does_not_retry_other_typeerror():
    inner = _FlakySampleTextModel([TypeError("unsupported operand type(s)")])
    model = _retry_wrapper(inner)
    with pytest.raises(TypeError, match="unsupported operand"):
        model.sample_text("bug")
    assert len(inner.sample_text_calls) == 1


def test_sample_text_does_not_retry_client_error():
    inner = _FlakySampleTextModel([_gemini_client_error()])
    model = _retry_wrapper(inner)
    with pytest.raises(Exception, match="INVALID_ARGUMENT|400"):
        model.sample_text("invalid")
    assert len(inner.sample_text_calls) == 1


def test_sample_text_exhausted_reraises_underlying_failure():
    failures = [
        _gemini_server_unavailable() for _ in _EXPECTED_SAMPLE_TEXT_RETRY_DELAYS
    ]
    failures.append(_gemini_server_unavailable())
    inner = _FlakySampleTextModel(list(failures))
    slept: list[float] = []
    model = _retry_wrapper(inner, sleep=slept.append)
    with pytest.raises(type(failures[-1]), match="UNAVAILABLE") as caught:
        model.sample_text("exhausted")
    assert caught.value is failures[-1]
    assert len(inner.sample_text_calls) == len(_EXPECTED_SAMPLE_TEXT_RETRY_DELAYS) + 1
    assert slept == list(_EXPECTED_SAMPLE_TEXT_RETRY_DELAYS)


def test_sample_text_retry_sleep_is_injectable():
    inner = _FlakySampleTextModel([_malformed_gemini_sample_typeerror()])
    slept: list[float] = []
    model = _retry_wrapper(inner, sleep=slept.append)
    assert model.sample_text("recover") == "ok:recover"
    assert slept == [_EXPECTED_SAMPLE_TEXT_RETRY_DELAYS[0]]


def test_sample_choice_is_delegated_without_retry():
    inner = _FlakySampleTextModel([_gemini_server_unavailable()])
    model = _retry_wrapper(inner)
    with pytest.raises(Exception, match="UNAVAILABLE"):
        model.sample_choice("pick", ["a", "b"], seed=7)
    assert inner.sample_choice_calls == [("pick", ["a", "b"], {"seed": 7})]
    assert inner.sample_text_calls == []


def test_concurrent_sample_text_retries_do_not_share_state():
    barrier = threading.Barrier(5)
    failures_per_call = 2

    class Inner:
        def __init__(self):
            self.lock = threading.Lock()
            self.attempts: dict[str, int] = {}

        def sample_text(self, prompt: str, **kwargs) -> str:
            barrier.wait(timeout=5)
            with self.lock:
                n = self.attempts.get(prompt, 0) + 1
                self.attempts[prompt] = n
            if n <= failures_per_call:
                raise _gemini_server_unavailable()
            return f"ok:{prompt}"

        def sample_choice(self, *args, **kwargs):
            raise AssertionError("sample_choice should not run")

    inner = Inner()
    slept_by_thread: dict[int, list[float]] = {}
    sleep_lock = threading.Lock()

    def sleep(seconds: float) -> None:
        with sleep_lock:
            slept_by_thread.setdefault(threading.get_ident(), []).append(seconds)

    model = _retry_wrapper(inner, sleep=sleep)
    prompts = [f"component-{i}" for i in range(5)]
    results: list[str | None] = [None] * 5
    errors: list[BaseException | None] = [None] * 5

    def run(index: int, prompt: str) -> None:
        try:
            results[index] = model.sample_text(prompt, temperature=0.1)
        except BaseException as exc:  # noqa: BLE001 — capture any leaked failure
            errors[index] = exc

    threads = [
        threading.Thread(target=run, args=(index, prompt))
        for index, prompt in enumerate(prompts)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert errors == [None] * 5
    assert results == [f"ok:{prompt}" for prompt in prompts]
    assert inner.attempts == {prompt: failures_per_call + 1 for prompt in prompts}
    expected_sleeps = list(_EXPECTED_SAMPLE_TEXT_RETRY_DELAYS[:failures_per_call])
    assert list(slept_by_thread.values()) == [expected_sleeps] * 5


def test_sample_text_retry_delays_are_snapshotted_per_wrapper():
    delays = [0.25, 0.75]
    inner = _FlakySampleTextModel(
        [_gemini_server_unavailable(), _gemini_server_unavailable()]
    )
    slept: list[float] = []
    model = _retry_wrapper(inner, sleep=slept.append, retry_delays=delays)
    delays.append(99.0)
    delays[0] = 0.0
    assert model.sample_text("isolated") == "ok:isolated"
    assert slept == [0.25, 0.75]
    assert len(inner.sample_text_calls) == 3


def test_build_gemini_language_model_wraps_sample_text_retries():
    from src.traitorsim.agents.concordia_player_backend import (
        build_gemini_language_model,
    )

    class FlakyGemini:
        def __init__(self, model_name: str, api_key=None, **kwargs):
            self.model_name = model_name
            self.api_key = api_key
            self.calls = 0

        def sample_text(self, prompt: str, **kwargs) -> str:
            self.calls += 1
            if self.calls == 1:
                raise _malformed_gemini_sample_typeerror()
            return f"recovered:{prompt}"

        def sample_choice(self, *args, **kwargs):
            raise AssertionError("construction/sample_text must not call sample_choice")

    config = GameConfig(
        gemini_model="gemini-test-model",
        gemini_api_key="not-a-live-key",
        agent_backend="concordia",
    )
    model = build_gemini_language_model(config, model_cls=FlakyGemini)
    assert model.model_name == "gemini-test-model"
    assert model.api_key == "not-a-live-key"
    assert model.sample_text("pre-act", max_tokens=8) == "recovered:pre-act"
    assert model.calls == 2


def test_entity_act_is_not_retried_on_failure():
    class BoomEntity(FakeConcordiaEntity):
        def act(self, action_spec=None) -> str:
            self.action_specs.append(action_spec)
            raise RuntimeError("503 UNAVAILABLE")

    entity = BoomEntity(name="Alice")
    backend = _backend_with_fake(entity, observer_index=0)
    with pytest.raises(RuntimeError, match="503 UNAVAILABLE"):
        asyncio.run(backend.cast_vote_async())
    assert len(entity.action_specs) == 1


_GEMINI_COMPATIBLE_FORBIDDEN_CONFIG_FIELDS = (
    "temperature",
    "top_p",
    "top_k",
    "candidate_count",
)


def _forbid_concordia_gemini_model(monkeypatch) -> None:
    from src.traitorsim.agents import concordia_player_backend as cpb

    def _boom() -> None:
        raise AssertionError(
            "gemini-3.7-flash/gemini-3.8-flash must not use Concordia GeminiModel"
        )

    monkeypatch.setattr(cpb, "ensure_concordia_runtime", _boom)


class _FakeThinkingLevel:
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class _FakeThinkingConfig:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _FakeSafetySetting:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _FakeGenerateContentConfig:
    def __init__(self, **kwargs):
        self._fields = dict(kwargs)
        self.__dict__.update(kwargs)


class _FakeGenaiTypes:
    ThinkingLevel = _FakeThinkingLevel
    ThinkingConfig = _FakeThinkingConfig
    SafetySetting = _FakeSafetySetting
    GenerateContentConfig = _FakeGenerateContentConfig


class _FakeGenaiModels:
    def __init__(self, recorder: list, text: str | None):
        self._recorder = recorder
        self._text = text

    def generate_content(self, **kwargs):
        self._recorder.append(dict(kwargs))
        return SimpleNamespace(text=self._text)


class _FakeGenaiClient:
    def __init__(self, recorder: list, text: str | None = "READY"):
        self.models = _FakeGenaiModels(recorder, text)


def _recorded_config_fields(config) -> dict:
    if config is None:
        return {}
    if isinstance(config, dict):
        return dict(config)
    fields = getattr(config, "_fields", None)
    if isinstance(fields, dict):
        return dict(fields)
    return {
        key: value for key, value in vars(config).items() if not key.startswith("_")
    }


def _thinking_level_name(fields: dict) -> str:
    raw = fields.get("thinking_level")
    thinking_config = fields.get("thinking_config")
    if raw is None and thinking_config is not None:
        raw = (
            thinking_config.get("thinking_level")
            if isinstance(thinking_config, dict)
            else getattr(thinking_config, "thinking_level", None)
        )
    if raw is None:
        return ""
    return str(getattr(raw, "value", None) or getattr(raw, "name", None) or raw)


def test_gemini_37_sample_text_omits_legacy_fields_uses_thinking_level():
    from src.traitorsim.agents.concordia_player_backend import (
        SampleTextRetryWrapper,
        build_gemini_language_model,
    )

    recorder: list[dict] = []
    config = GameConfig(
        gemini_model="gemini-3.7-flash",
        gemini_api_key="not-a-live-key",
        agent_backend="concordia",
    )
    model = build_gemini_language_model(
        config,
        client=_FakeGenaiClient(recorder, text="READY"),
        types_module=_FakeGenaiTypes,
    )
    assert isinstance(model, SampleTextRetryWrapper)
    result = model.sample_text(
        "Reply READY",
        max_tokens=32,
        terminators=("END",),
        temperature=0.2,
        top_p=0.9,
        top_k=40,
        seed=7,
    )
    assert result == "READY"
    assert len(recorder) == 1
    request = recorder[0]
    assert request["model"] == "gemini-3.7-flash"
    assert request["contents"] == "Reply READY"
    fields = _recorded_config_fields(request.get("config"))
    for forbidden in _GEMINI_COMPATIBLE_FORBIDDEN_CONFIG_FIELDS:
        assert forbidden not in fields
    assert fields.get("max_output_tokens") == 32
    assert fields.get("stop_sequences") == ["END"]
    assert fields.get("response_mime_type") == "text/plain"
    assert fields.get("seed") == 7
    assert fields.get("safety_settings")
    assert _thinking_level_name(fields).upper().endswith("LOW")


def test_gemini_37_sample_choice_uses_compatible_sample_text():
    from src.traitorsim.agents.concordia_player_backend import (
        build_gemini_language_model,
    )

    recorder: list[dict] = []
    config = GameConfig(
        gemini_model="gemini-3.7-flash",
        gemini_api_key="not-a-live-key",
        agent_backend="concordia",
    )
    model = build_gemini_language_model(
        config,
        client=_FakeGenaiClient(recorder, text="(b)"),
        types_module=_FakeGenaiTypes,
    )
    inner = model._inner
    sample_text_calls: list[tuple[str, dict]] = []
    original_sample_text = inner.sample_text

    def tracking_sample_text(prompt: str, **kwargs):
        sample_text_calls.append((prompt, dict(kwargs)))
        return original_sample_text(prompt, **kwargs)

    inner.sample_text = tracking_sample_text
    idx, choice, info = model.sample_choice("Which player?", ["a", "b", "c"], seed=3)
    assert (idx, choice) == (1, "b")
    assert isinstance(info, dict)
    assert sample_text_calls
    assert recorder
    for request in recorder:
        fields = _recorded_config_fields(request.get("config"))
        for forbidden in _GEMINI_COMPATIBLE_FORBIDDEN_CONFIG_FIELDS:
            assert forbidden not in fields
        assert _thinking_level_name(fields).upper().endswith("LOW")
        assert request["model"] == "gemini-3.7-flash"


def test_gemini_38_sample_text_omits_legacy_fields_uses_thinking_level(monkeypatch):
    from src.traitorsim.agents.concordia_player_backend import (
        SampleTextRetryWrapper,
        build_gemini_language_model,
    )

    _forbid_concordia_gemini_model(monkeypatch)
    recorder: list[dict] = []
    config = GameConfig(
        gemini_model="gemini-3.8-flash",
        gemini_api_key="not-a-live-key",
        agent_backend="concordia",
    )
    model = build_gemini_language_model(
        config,
        client=_FakeGenaiClient(recorder, text="READY"),
        types_module=_FakeGenaiTypes,
    )
    assert isinstance(model, SampleTextRetryWrapper)
    result = model.sample_text(
        "Reply READY",
        max_tokens=32,
        terminators=("END",),
        temperature=0.2,
        top_p=0.9,
        top_k=40,
        seed=7,
    )
    assert result == "READY"
    assert len(recorder) == 1
    request = recorder[0]
    assert request["model"] == "gemini-3.8-flash"
    assert request["contents"] == "Reply READY"
    assert not isinstance(request["contents"], list)
    fields = _recorded_config_fields(request.get("config"))
    for forbidden in _GEMINI_COMPATIBLE_FORBIDDEN_CONFIG_FIELDS:
        assert forbidden not in fields
    assert fields.get("max_output_tokens") == 32
    assert fields.get("stop_sequences") == ["END"]
    assert fields.get("response_mime_type") == "text/plain"
    assert fields.get("seed") == 7
    assert fields.get("safety_settings")
    assert _thinking_level_name(fields).upper().endswith("LOW")


def test_gemini_38_sample_choice_uses_compatible_sample_text(monkeypatch):
    from src.traitorsim.agents.concordia_player_backend import (
        build_gemini_language_model,
    )

    _forbid_concordia_gemini_model(monkeypatch)
    recorder: list[dict] = []
    config = GameConfig(
        gemini_model="gemini-3.8-flash",
        gemini_api_key="not-a-live-key",
        agent_backend="concordia",
    )
    model = build_gemini_language_model(
        config,
        client=_FakeGenaiClient(recorder, text="(b)"),
        types_module=_FakeGenaiTypes,
    )
    inner = model._inner
    sample_text_calls: list[tuple[str, dict]] = []
    original_sample_text = inner.sample_text

    def tracking_sample_text(prompt: str, **kwargs):
        sample_text_calls.append((prompt, dict(kwargs)))
        return original_sample_text(prompt, **kwargs)

    inner.sample_text = tracking_sample_text
    idx, choice, info = model.sample_choice("Which player?", ["a", "b", "c"], seed=3)
    assert (idx, choice) == (1, "b")
    assert isinstance(info, dict)
    assert sample_text_calls
    assert recorder
    for request in recorder:
        fields = _recorded_config_fields(request.get("config"))
        for forbidden in _GEMINI_COMPATIBLE_FORBIDDEN_CONFIG_FIELDS:
            assert forbidden not in fields
        assert _thinking_level_name(fields).upper().endswith("LOW")
        assert request["model"] == "gemini-3.8-flash"
        assert not isinstance(request["contents"], list)


def test_gemini_38_none_response_text_becomes_empty(monkeypatch):
    from src.traitorsim.agents.concordia_player_backend import (
        build_gemini_language_model,
    )

    _forbid_concordia_gemini_model(monkeypatch)
    recorder: list[dict] = []
    config = GameConfig(
        gemini_model="gemini-3.8-flash",
        gemini_api_key="not-a-live-key",
        agent_backend="concordia",
    )
    model = build_gemini_language_model(
        config,
        client=_FakeGenaiClient(recorder, text=None),
        types_module=_FakeGenaiTypes,
    )
    assert model._inner.sample_text("Reply READY") == ""
    assert len(recorder) == 1
    assert recorder[0]["model"] == "gemini-3.8-flash"


def test_default_gemini_model_routes_compatible_38_request(monkeypatch):
    from src.traitorsim.agents.concordia_player_backend import (
        build_gemini_language_model,
    )

    _forbid_concordia_gemini_model(monkeypatch)
    recorder: list[dict] = []
    config = GameConfig(
        gemini_api_key="not-a-live-key",
        agent_backend="concordia",
    )
    model = build_gemini_language_model(
        config,
        client=_FakeGenaiClient(recorder, text="READY"),
        types_module=_FakeGenaiTypes,
    )
    assert config.gemini_model == "gemini-3.8-flash"
    assert model.sample_text("Reply READY") == "READY"
    assert recorder[0]["model"] == "gemini-3.8-flash"


def test_non_37_model_uses_injected_legacy_class():
    from src.traitorsim.agents.concordia_player_backend import (
        build_gemini_language_model,
    )

    constructed: list[tuple[str, str | None]] = []

    class LegacyGemini:
        def __init__(self, model_name: str, api_key=None, **kwargs):
            constructed.append((model_name, api_key))
            self.model_name = model_name
            self.api_key = api_key

        def sample_text(self, prompt: str, **kwargs) -> str:
            return f"legacy:{prompt}"

        def sample_choice(self, prompt: str, responses, **kwargs):
            return 0, responses[0], {"path": "legacy"}

    config = GameConfig(
        gemini_model="gemini-2.5-pro",
        gemini_api_key="not-a-live-key",
        agent_backend="concordia",
    )
    model = build_gemini_language_model(config, model_cls=LegacyGemini)
    assert constructed == [("gemini-2.5-pro", "not-a-live-key")]
    assert model.sample_text("hi") == "legacy:hi"
    assert model.sample_choice("pick", ["a", "b"]) == (0, "a", {"path": "legacy"})

"""Focused tests for the opt-in Concordia player-backend pilot."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re
import sys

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


def test_vote_exposes_only_legal_targets_and_reuses_mcp_validation():
    from src.traitorsim.mcp.game_tools import cast_vote

    entity = FakeConcordiaEntity(name="Alice")
    entity.next_action = "player_03"
    backend = _backend_with_fake(entity, observer_index=0)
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

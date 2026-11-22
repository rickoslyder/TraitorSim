"""Flask-client tests for opt-in Concordia player-service wiring.

No provider/network calls. Factory and backends are fakes.
"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from src.traitorsim.agents.concordia_player_backend import ConcordiaUnavailableError
from src.traitorsim.core.enums import Role
from src.traitorsim.core.game_state import Player

ALICE = {
    "id": "player_00",
    "name": "Alice",
    "role": "traitor",
    "alive": True,
    "personality": {},
    "stats": {},
}
CARA = {
    "id": "player_02",
    "name": "Cara",
    "role": "faithful",
    "alive": True,
    "personality": {},
    "stats": {},
}
DAN = {
    "id": "player_03",
    "name": "Dan",
    "role": "faithful",
    "alive": True,
    "personality": {},
    "stats": {},
}


class FakeMemoryManager:
    def __init__(self, player: Player, config: Any):
        self.player = player
        self.config = config
        self.initialized = False

    def initialize(self) -> None:
        self.initialized = True

    def get_suspicions(self) -> dict:
        return {}


class FakeSdkBackend:
    """Claude SDK-shaped fake: exposes tool_context like PlayerAgentSDK."""

    def __init__(self, player, game_state, memory_manager=None, config=None, **kwargs):
        self.player = player
        self.game_state = game_state
        self.memory_manager = memory_manager
        self.config = config
        self.tool_context: dict[str, Any] = {}
        self.reflections: list[list[str]] = []

    async def cast_vote_async(self) -> str:
        target = next(
            p.id for p in self.game_state.alive_players if p.id != self.player.id
        )
        self.tool_context["vote_result"] = {
            "target": target,
            "reasoning": "sdk-vote-reason",
        }
        return target

    async def choose_murder_victim_async(self) -> Optional[str]:
        target = next(
            p.id for p in self.game_state.alive_players if p.role == Role.FAITHFUL
        )
        self.tool_context["murder_result"] = {
            "victim": target,
            "reasoning": "sdk-murder-reason",
        }
        return target

    async def reflect_on_day_async(self, events) -> None:
        self.reflections.append(list(events))


class FakeConcordiaBackend:
    """Concordia-shaped fake: no tool_context; assignable game_state/player."""

    def __init__(self, player, game_state, memory_manager=None, config=None, **kwargs):
        self.player = player
        self.game_state = game_state
        self.memory_manager = memory_manager
        self.config = config
        self.votes: list[str] = []
        self.murders: list[str] = []
        self.reflections: list[list[str]] = []

    async def cast_vote_async(self) -> str:
        target = next(
            p.id for p in self.game_state.alive_players if p.id != self.player.id
        )
        self.votes.append(target)
        return target

    async def choose_murder_victim_async(self) -> Optional[str]:
        if self.player.role != Role.TRAITOR:
            return None
        target = next(
            p.id for p in self.game_state.alive_players if p.role == Role.FAITHFUL
        )
        self.murders.append(target)
        return target

    async def reflect_on_day_async(self, events) -> None:
        self.reflections.append(list(events))


def _game_state_payload(players: list[dict]) -> dict:
    return {
        "day": 3,
        "phase": "round_table",
        "prize_pot": 12000.0,
        "players": players,
        "trust_matrix": True,
        "murdered_players": [],
        "banished_players": [],
        "last_murder_victim": None,
    }


@pytest.fixture
def agent_service(monkeypatch):
    from src.traitorsim.agents import agent_service as svc

    svc.agent = None
    monkeypatch.setattr(svc, "MemoryManager", FakeMemoryManager)
    monkeypatch.setattr(svc, "ensure_concordia_runtime", lambda: None, raising=False)
    for key in (
        "TRAITORSIM_AGENT_BACKEND",
        "TRAITORSIM_AGENT_PROVIDER",
        "TRAITORSIM_AGENT_MODEL",
        "TRAITORSIM_AGENT_FALLBACK",
        "TRAITORSIM_GEMINI_MODEL",
        "GEMINI_API_KEY",
        "ZAI_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    yield svc
    svc.agent = None


@pytest.fixture
def client(agent_service):
    return agent_service.app.test_client()


def _patch_factory(monkeypatch, agent_service, fake_cls, captured: dict):
    def factory(player, game_state, memory_manager=None, *, config=None, **kwargs):
        captured["player"] = player
        captured["game_state"] = game_state
        captured["memory_manager"] = memory_manager
        captured["config"] = config
        captured["kwargs"] = kwargs
        backend = fake_cls(player, game_state, memory_manager, config, **kwargs)
        captured["backend"] = backend
        return backend

    monkeypatch.setattr(agent_service, "create_player_backend", factory, raising=False)
    return factory


def test_health_reports_default_backend_when_uninitialized(client):
    response = client.get("/health")
    assert response.status_code == 503
    body = response.get_json()
    assert body["status"] == "not_initialized"
    assert body["backend"] == "claude_sdk"
    assert "player_id" not in body


def test_initialize_defaults_to_claude_sdk_and_reports_backend(
    client, agent_service, monkeypatch
):
    captured: dict = {}
    _patch_factory(monkeypatch, agent_service, FakeSdkBackend, captured)

    response = client.post("/initialize", json={"player": ALICE})
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "initialized"
    assert body["player_id"] == "player_00"
    assert body["player_name"] == "Alice"
    assert body["backend"] == "claude_sdk"
    assert captured["config"].agent_backend == "claude_sdk"
    assert isinstance(agent_service.agent, FakeSdkBackend)


def test_initialize_selects_concordia_and_wires_config_without_leaking_secrets(
    client, agent_service, monkeypatch
):
    captured: dict = {}
    _patch_factory(monkeypatch, agent_service, FakeConcordiaBackend, captured)
    monkeypatch.setenv("TRAITORSIM_AGENT_BACKEND", "concordia")
    monkeypatch.setenv("TRAITORSIM_AGENT_PROVIDER", "anthropic")
    monkeypatch.setenv("TRAITORSIM_AGENT_MODEL", "claude-test-model")
    monkeypatch.setenv("TRAITORSIM_AGENT_FALLBACK", "true")
    monkeypatch.setenv("TRAITORSIM_GEMINI_MODEL", "gemini-test-model")
    monkeypatch.setenv("GEMINI_API_KEY", "secret-test-key-should-not-leak")
    monkeypatch.setenv("ZAI_API_KEY", "zai-test-key-should-not-leak")

    response = client.post("/initialize", json={"player": ALICE})
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "initialized"
    assert body["backend"] == "concordia"
    dumped = str(body)
    assert "secret-test-key-should-not-leak" not in dumped
    assert "zai-test-key-should-not-leak" not in dumped
    assert "gemini_api_key" not in body
    assert "zai_api_key" not in body

    config = captured["config"]
    assert config.agent_backend == "concordia"
    assert config.agent_model_provider == "anthropic"
    assert config.agent_model == "claude-test-model"
    assert config.agent_fallback_enabled is True
    assert config.gemini_model == "gemini-test-model"
    assert config.gemini_api_key == "secret-test-key-should-not-leak"
    assert config.zai_api_key == "zai-test-key-should-not-leak"
    assert isinstance(agent_service.agent, FakeConcordiaBackend)


def test_health_reports_selected_backend_after_initialize(
    client, agent_service, monkeypatch
):
    captured: dict = {}
    _patch_factory(monkeypatch, agent_service, FakeConcordiaBackend, captured)
    monkeypatch.setenv("TRAITORSIM_AGENT_BACKEND", "concordia")
    init = client.post("/initialize", json={"player": ALICE})
    assert init.status_code == 200

    response = client.get("/health")
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "ok"
    assert body["player_id"] == "player_00"
    assert body["player_name"] == "Alice"
    assert body["role"] == "traitor"
    assert body["backend"] == "concordia"


def test_invalid_backend_fails_closed_without_partial_global(
    client, agent_service, monkeypatch
):
    def memory_must_not_initialize(*args, **kwargs):
        raise AssertionError("invalid backend reached memory initialization")

    monkeypatch.setattr(agent_service, "MemoryManager", memory_must_not_initialize)
    monkeypatch.setenv("TRAITORSIM_AGENT_BACKEND", "not_a_real_backend")
    response = client.post("/initialize", json={"player": ALICE})
    assert response.status_code == 500
    body = response.get_json()
    assert "not_a_real_backend" in body["error"]
    assert body.get("backend") == "not_a_real_backend"
    assert agent_service.agent is None


def test_failed_reinitialization_clears_previously_active_agent(
    client, agent_service, monkeypatch
):
    captured: dict = {}
    _patch_factory(monkeypatch, agent_service, FakeSdkBackend, captured)
    assert client.post("/initialize", json={"player": ALICE}).status_code == 200
    assert agent_service.agent is captured["backend"]

    monkeypatch.setenv("TRAITORSIM_AGENT_BACKEND", "not_a_real_backend")
    failed = client.post("/initialize", json={"player": ALICE})

    assert failed.status_code == 500
    assert "not_a_real_backend" in failed.get_json()["error"]
    assert agent_service.agent is None
    assert client.get("/health").status_code == 503


def test_concordia_init_failure_does_not_leave_partial_global(
    client, agent_service, monkeypatch
):
    def boom(*args, **kwargs):
        raise ConcordiaUnavailableError(
            "Concordia backend requires Python >=3.12 and the optional extra "
            "`pip install 'traitorsim[concordia]'`."
        )

    def memory_must_not_initialize(*args, **kwargs):
        raise AssertionError("missing Concordia runtime reached memory initialization")

    monkeypatch.setenv("TRAITORSIM_AGENT_BACKEND", "concordia")
    monkeypatch.setattr(agent_service, "ensure_concordia_runtime", boom, raising=False)
    monkeypatch.setattr(agent_service, "MemoryManager", memory_must_not_initialize)

    response = client.post("/initialize", json={"player": ALICE})
    assert response.status_code == 500
    body = response.get_json()
    assert body["backend"] == "concordia"
    assert "pip install" in body["error"]
    assert "traitorsim[concordia]" in body["error"]
    assert agent_service.agent is None
    health = client.get("/health")
    assert health.status_code == 503
    assert health.get_json()["status"] == "not_initialized"


def test_concordia_vote_murder_reflect_without_tool_context(
    client, agent_service, monkeypatch
):
    captured: dict = {}
    _patch_factory(monkeypatch, agent_service, FakeConcordiaBackend, captured)
    monkeypatch.setenv("TRAITORSIM_AGENT_BACKEND", "concordia")
    assert client.post("/initialize", json={"player": ALICE}).status_code == 200
    backend = captured["backend"]
    assert not hasattr(backend, "tool_context")

    payload = {"game_state": _game_state_payload([ALICE, CARA, DAN])}
    vote = client.post("/vote", json=payload)
    assert vote.status_code == 200
    vote_body = vote.get_json()
    assert vote_body["voter_id"] == "player_00"
    assert vote_body["target_player_id"] in {"player_02", "player_03"}
    assert "reasoning" in vote_body
    assert isinstance(vote_body["reasoning"], str)
    assert vote_body["reasoning"]
    assert backend.player.id == "player_00"
    assert backend.player.role == Role.TRAITOR
    assert [p.id for p in backend.game_state.players] == [
        "player_00",
        "player_02",
        "player_03",
    ]
    assert backend.votes == [vote_body["target_player_id"]]

    murder = client.post("/choose_murder_victim", json=payload)
    assert murder.status_code == 200
    murder_body = murder.get_json()
    assert murder_body["traitor_id"] == "player_00"
    assert murder_body["target_player_id"] in {"player_02", "player_03"}
    assert murder_body["reasoning"]
    assert backend.murders == [murder_body["target_player_id"]]

    reflect = client.post(
        "/reflect", json={**payload, "events": ["Cara won the mission"]}
    )
    assert reflect.status_code == 200
    reflect_body = reflect.get_json()
    assert reflect_body["status"] == "completed"
    assert reflect_body["player_id"] == "player_00"
    assert backend.reflections == [["Cara won the mission"]]


def test_sdk_vote_still_uses_tool_context_reasoning(client, agent_service, monkeypatch):
    captured: dict = {}
    _patch_factory(monkeypatch, agent_service, FakeSdkBackend, captured)
    assert client.post("/initialize", json={"player": ALICE}).status_code == 200

    payload = {"game_state": _game_state_payload([ALICE, CARA, DAN])}
    vote = client.post("/vote", json=payload)
    assert vote.status_code == 200
    assert vote.get_json()["reasoning"] == "sdk-vote-reason"

    murder = client.post("/choose_murder_victim", json=payload)
    assert murder.status_code == 200
    assert murder.get_json()["reasoning"] == "sdk-murder-reason"


def test_faithful_cannot_murder_on_either_backend(client, agent_service, monkeypatch):
    captured: dict = {}
    _patch_factory(monkeypatch, agent_service, FakeConcordiaBackend, captured)
    monkeypatch.setenv("TRAITORSIM_AGENT_BACKEND", "concordia")
    faithful = dict(CARA)
    assert client.post("/initialize", json={"player": faithful}).status_code == 200

    payload = {"game_state": _game_state_payload([ALICE, CARA, DAN])}
    murder = client.post("/choose_murder_victim", json=payload)
    assert murder.status_code == 403
    assert murder.get_json()["error"] == "Only traitors can murder"
    assert captured["backend"].murders == []

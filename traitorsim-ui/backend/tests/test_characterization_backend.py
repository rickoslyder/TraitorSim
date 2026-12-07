"""Characterization tests pinning backend runner, lobby, and WebSocket hub
behavior across Architectural Hardening Wave 1.
"""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import lobby as lobby_router
from app.routers import runner as runner_router
from app.services.runner_manager import GameRun, get_runner_manager, reset_runner_manager
from app.websocket.hub import GameConnection, WebSocketHub


@pytest.fixture(autouse=True)
def reset_state():
    lobby_router._lobbies.clear()
    reset_runner_manager()
    yield
    lobby_router._lobbies.clear()
    reset_runner_manager()


def test_runner_status_idle():
    client = TestClient(app)
    resp = client.get("/api/games/run/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["running"] is False
    assert body["game_id"] is None


def test_runner_stop_when_idle_returns_400():
    client = TestClient(app)
    resp = client.post("/api/games/run/stop")
    assert resp.status_code == 400


def test_runner_parse_log_line_extracts_progress():
    manager = get_runner_manager()
    run = GameRun(
        id="game_initial",
        status="running",
        started_at="2026-01-01T00:00:00+00:00",
        generation=1,
    )
    manager._current_run = run
    runner_router._parse_log_line("Event log session: game_20260101_120000")
    runner_router._parse_log_line("=== DAY 3 ===")
    runner_router._parse_log_line("--- Round Table Phase ---")
    runner_router._parse_log_line("Prize pot: $25,000")
    runner_router._parse_log_line("12 players remaining")
    runner_router._parse_log_line("🏆 WINNERS: FAITHFUL")

    assert run.id == "game_20260101_120000"
    assert run.current_day == 3
    assert run.current_phase == "roundtable"
    assert run.prize_pot == 25000
    assert run.alive_players == 12
    assert run.winner == "FAITHFUL"


def test_lobby_create_join_ready_flow():
    client = TestClient(app)

    create_resp = client.post(
        "/api/lobby/create",
        json={
            "name": "Test Castle",
            "host_display_name": "Alice",
            "max_players": 6,
            "num_traitors": 1,
            "rule_set": "uk",
        },
    )
    assert create_resp.status_code == 200
    created = create_resp.json()
    game_id = created["game_id"]
    host_token = created["token"]

    join_resp = client.post(
        f"/api/lobby/{game_id}/join",
        json={"display_name": "Bob"},
    )
    assert join_resp.status_code == 200
    bob_token = join_resp.json()["token"]

    # Starting before everyone ready fails with 400
    start_early = client.post(f"/api/lobby/{game_id}/start?token={host_token}")
    assert start_early.status_code == 400

    # Non-host cannot start
    start_non_host = client.post(f"/api/lobby/{game_id}/start?token={bob_token}")
    assert start_non_host.status_code == 403

    # Ready both players
    assert client.post(f"/api/lobby/{game_id}/ready?token={host_token}", json={"ready": True}).status_code == 200
    assert client.post(f"/api/lobby/{game_id}/ready?token={bob_token}", json={"ready": True}).status_code == 200

    lobby_state = client.get(f"/api/lobby/{game_id}").json()
    assert len(lobby_state["players"]) == 2
    assert all(p["ready"] for p in lobby_state["players"])


@pytest.mark.asyncio
async def test_websocket_hub_connect_broadcast_disconnect():
    hub = WebSocketHub()
    ws1 = AsyncMock()
    ws2 = AsyncMock()

    c1 = GameConnection(websocket=ws1, player_id="p1", game_id="g1")
    c2 = GameConnection(websocket=ws2, player_id="p2", game_id="g1")
    await hub.connect(c1)
    await hub.connect(c2)

    await hub.broadcast_to_game("g1", {"type": "ping"})
    ws1.send_json.assert_awaited_once_with({"type": "ping"})
    ws2.send_json.assert_awaited_once_with({"type": "ping"})

    await hub.disconnect("g1", "p1", connection=c1)
    assert hub.get_game_stats("g1")["connected_players"] == 1

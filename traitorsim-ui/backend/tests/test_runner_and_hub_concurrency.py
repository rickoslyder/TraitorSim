"""Concurrency and lifecycle hardening tests for GameRunnerManager,
WebSocketHub reconnect fencing, websocket routing, analysis & upload safety.
"""

import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import analysis as analysis_router
from app.routers import websocket as ws_router
from app.services.runner_manager import (
    GameRunnerManager,
    MAX_LOG_LINES,
    RunnerStatus,
)
from app.websocket.hub import GameConnection, WebSocketHub, reset_hub
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_state import GameState, Player


class _FakeStdout:
    def __init__(self, lines: list[bytes], release_event: asyncio.Event | None = None):
        self._lines = list(lines)
        self._release = release_event

    async def readline(self) -> bytes:
        if self._release is not None and not self._lines:
            await self._release.wait()
            return b""
        if not self._lines:
            return b""
        return self._lines.pop(0)


class _FakeProcess:
    def __init__(
        self,
        lines: list[bytes] | None = None,
        returncode: int = 0,
        block_until_terminated: bool = False,
    ):
        self.pid = -1  # Skip os.killpg in unit tests; use terminate()/kill()
        self.returncode: int | None = None
        self._final_rc = returncode
        self._terminated = asyncio.Event()
        self.terminated_count = 0
        self.killed_count = 0
        self.stdout = _FakeStdout(
            lines or [],
            release_event=self._terminated if block_until_terminated else None,
        )

    def terminate(self) -> None:
        self.terminated_count += 1
        self._final_rc = -15
        self._terminated.set()

    def kill(self) -> None:
        self.killed_count += 1
        self._final_rc = -9
        self._terminated.set()

    async def wait(self) -> int:
        if self.stdout._release is not None:
            await self._terminated.wait()
        self.returncode = self._final_rc
        return self._final_rc


class TestGameRunnerManagerConcurrency:
    @pytest.mark.asyncio
    async def test_stop_during_starting_kills_late_spawned_process_no_zombie(self):
        """Reproduces Bug #2 (modeled in GameRunnerLifecycle.tla):
        stop() arrives while status == STARTING before subprocess creation returns.
        Late-spawned process MUST be terminated and status MUST end in STOPPED.
        """
        spawn_gate = asyncio.Event()
        spawned_proc = _FakeProcess(block_until_terminated=True)

        async def slow_spawner(_req, _run):
            await spawn_gate.wait()
            return spawned_proc

        manager = GameRunnerManager(spawner=slow_spawner)
        run = await manager.start({})
        assert run.status == RunnerStatus.STARTING.value

        stop_task = asyncio.create_task(manager.stop())
        await asyncio.sleep(0)
        assert run.status == RunnerStatus.STOPPING.value

        # Now let spawn complete AFTER stop was requested
        spawn_gate.set()
        stopped_run = await stop_task

        assert stopped_run.status == RunnerStatus.STOPPED.value
        assert spawned_proc.terminated_count >= 1
        assert manager._process is None

    @pytest.mark.asyncio
    async def test_stop_during_running_ends_stopped_not_failed(self):
        """Reproduces Bug #1: stop() while streaming stdout MUST NOT cause
        AttributeError on NoneType._process or flip status to FAILED.
        """
        proc = _FakeProcess(
            lines=[b"=== DAY 1 ===\n", b"--- Mission Phase ---\n"],
            block_until_terminated=True,
        )

        async def spawner(_req, _run):
            return proc

        manager = GameRunnerManager(spawner=spawner)
        run = await manager.start({})
        # Wait until running and streaming
        for _ in range(20):
            if run.status == RunnerStatus.RUNNING.value and run.total_log_lines >= 2:
                break
            await asyncio.sleep(0.005)
        assert run.status == RunnerStatus.RUNNING.value

        stopped = await manager.stop()
        assert stopped.status == RunnerStatus.STOPPED.value
        assert stopped.error is None
        assert proc.terminated_count == 1

    @pytest.mark.asyncio
    async def test_rapid_stop_and_restart_generation_fence(self):
        """Starting a second run after stopping the first must increment generation
        and never let the first run overwrite the second run's status.
        """
        proc1 = _FakeProcess(block_until_terminated=True)
        proc2 = _FakeProcess(lines=[b"=== DAY 2 ===\n", b"WINNERS: FAITHFUL\n"], returncode=0)
        procs = [proc1, proc2]

        async def spawner(_req, _run):
            return procs.pop(0)

        manager = GameRunnerManager(spawner=spawner)
        run1 = await manager.start({})
        assert run1.generation == 1
        for _ in range(20):
            if run1.status == RunnerStatus.RUNNING.value:
                break
            await asyncio.sleep(0.005)

        await manager.stop()
        assert run1.status == RunnerStatus.STOPPED.value

        run2 = await manager.start({})
        assert run2.generation == 2
        assert manager._task is not None
        await manager._task

        assert run2.status == RunnerStatus.COMPLETED.value
        assert run2.winner == "FAITHFUL"
        assert manager.current_run is run2

    @pytest.mark.asyncio
    async def test_log_buffer_is_bounded(self):
        lines = [f"line {i}\n".encode() for i in range(MAX_LOG_LINES + 250)]
        proc = _FakeProcess(lines=lines, returncode=0)

        async def spawner(_req, _run):
            return proc

        manager = GameRunnerManager(spawner=spawner)
        run = await manager.start({})
        assert manager._task is not None
        await manager._task

        assert run.status == RunnerStatus.COMPLETED.value
        assert len(run.log_lines) == MAX_LOG_LINES
        assert run.total_log_lines == MAX_LOG_LINES + 250


class TestWebSocketHubReconnectAndRoute:
    @pytest.mark.asyncio
    async def test_stale_disconnect_cannot_evict_reconnected_socket(self):
        """Reproduces Bug #4 (modeled in WebSocketHubReconnect.tla):
        Player reconnects -> old handler's finally: disconnect(connection=old_conn)
        MUST NOT delete the new active connection.
        """
        hub = WebSocketHub()
        old_ws = AsyncMock()
        new_ws = AsyncMock()

        old_conn = GameConnection(websocket=old_ws, player_id="p1", game_id="g1")
        new_conn = GameConnection(websocket=new_ws, player_id="p1", game_id="g1")

        await hub.connect(old_conn)
        assert old_conn.generation == 1

        # Player reconnects before old handler runs disconnect()
        await hub.connect(new_conn)
        assert new_conn.generation == 2
        old_ws.close.assert_awaited_once()

        # Old handler finishes and calls disconnect(connection=old_conn)
        removed = await hub.disconnect("g1", "p1", connection=old_conn)
        assert removed is False

        # New connection MUST remain active and receive messages
        assert hub.connections["g1"]["p1"] is new_conn
        await hub.send_to_player("g1", "p1", {"type": "hello"})
        new_ws.send_json.assert_awaited_once_with({"type": "hello"})

    def test_build_game_state_works_with_list_players(self):
        hub = WebSocketHub()
        state = GameState(
            day=2,
            phase=GamePhase.ROUNDTABLE,
            prize_pot=15000.0,
            players=[
                Player(id="p1", name="Alice", role=Role.TRAITOR),
                Player(id="p2", name="Bob", role=Role.TRAITOR),
                Player(id="p3", name="Cara", role=Role.FAITHFUL),
            ],
        )

        class _StubEngine:
            game_id = "g_list"
            game_state = state

        payload = hub._build_game_state(_StubEngine(), "p1")
        assert payload["my_player_id"] == "p1"
        assert payload["my_role"] == "TRAITOR"
        assert len(payload["fellow_traitors"]) == 1
        assert payload["fellow_traitors"][0]["id"] == "p2"
        # Faithful player's role is hidden while alive
        cara_view = next(p for p in payload["players"] if p["id"] == "p3")
        assert "role" not in cara_view

    def test_websocket_route_mounted_at_ws_game_game_id(self):
        """Verifies Bug #5 fix: frontend connects to /ws/game/{game_id}."""
        reset_hub()
        token = ws_router.create_session("g_ws", "p1", "Alice", is_host=True)
        client = TestClient(app)
        with client.websocket_connect(f"/ws/game/g_ws?token={token}") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "waiting"


@pytest.mark.asyncio
async def test_breakfast_analysis_missing_game_no_unbound_local_error(monkeypatch):
    """Verifies Bug #7 fix: missing game does not raise UnboundLocalError."""
    monkeypatch.setattr(
        analysis_router.db,
        "get_events_by_type",
        AsyncMock(return_value=[{"day": 1, "data": {"order": ["p1"], "last_to_arrive": "p1"}}]),
    )
    monkeypatch.setattr(analysis_router.db, "get_game", AsyncMock(return_value=None))

    result = await analysis_router.get_breakfast_analysis("missing_game")
    assert result["suspicious_patterns"] == []
    assert result["total_days"] == 1

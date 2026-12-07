"""Concurrency and lifecycle hardening tests for GameRunnerManager,
WebSocketHub reconnect fencing, websocket routing, analysis & upload safety.
"""

import asyncio
from pathlib import Path
import tempfile
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocket

from app.main import app
from app.routers import analysis as analysis_router
from app.routers import games as games_router
from app.routers import websocket as ws_router
from app.services import runner_manager as runner_manager_module
from app.services.runner_manager import (
    GameRunnerManager,
    MAX_LOG_LINES,
    RunnerStatus,
)
from app.websocket import hub as hub_module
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

    @pytest.mark.asyncio
    async def test_killpg_guard_never_signals_own_process_group(self, monkeypatch):
        """Finding 6: os.killpg MUST NOT be called when child shares backend pgid."""
        manager = GameRunnerManager()
        own_pgid = 4242
        killpg_calls: list[tuple[int, int]] = []

        monkeypatch.setattr(runner_manager_module.os, "getpgrp", lambda: own_pgid)
        monkeypatch.setattr(
            runner_manager_module.os,
            "getpgid",
            lambda pid: own_pgid if pid == 100 else 9999,
        )
        monkeypatch.setattr(
            runner_manager_module.os,
            "killpg",
            lambda pgid, sig: killpg_calls.append((pgid, sig)),
        )

        same_group_proc = _FakeProcess()
        same_group_proc.pid = 100
        manager._terminate_process(same_group_proc)
        manager._kill_process(same_group_proc)
        assert killpg_calls == []
        assert same_group_proc.terminated_count == 1
        assert same_group_proc.killed_count == 1

        isolated_proc = _FakeProcess()
        isolated_proc.pid = 200
        manager._terminate_process(isolated_proc)
        manager._kill_process(isolated_proc)
        assert len(killpg_calls) == 2
        assert killpg_calls[0][0] == 9999
        assert killpg_calls[1][0] == 9999
        assert isolated_proc.terminated_count == 0
        assert isolated_proc.killed_count == 0

    @pytest.mark.asyncio
    async def test_status_remains_running_and_active_while_stopping_and_reaps_killed(
        self, monkeypatch
    ):
        """Finding 6: status reports running/active=True while stopping and reaps killed proc."""
        monkeypatch.setattr(runner_manager_module, "STOP_GRACE_SECONDS", 0.05)
        monkeypatch.setattr(runner_manager_module, "KILL_REAP_TIMEOUT_SECONDS", 0.5)

        class _StubbornProcess(_FakeProcess):
            def __init__(self):
                super().__init__(block_until_terminated=True)
                self.wait_called_after_kill = False

            def terminate(self) -> None:
                # Ignore SIGTERM to force grace-period timeout + SIGKILL + reap
                self.terminated_count += 1

            async def wait(self) -> int:
                await self._terminated.wait()
                if self.killed_count > 0:
                    self.wait_called_after_kill = True
                self.returncode = self._final_rc
                return self._final_rc

        proc = _StubbornProcess()

        async def spawner(_req, _run):
            return proc

        manager = GameRunnerManager(spawner=spawner)
        run = await manager.start({})
        for _ in range(20):
            if run.status == RunnerStatus.RUNNING.value:
                break
            await asyncio.sleep(0.005)

        stop_task = asyncio.create_task(manager.stop())
        await asyncio.sleep(0.01)
        stopping_status = manager.get_status_dict()
        assert stopping_status["status"] == RunnerStatus.STOPPING.value
        assert stopping_status["running"] is True
        assert stopping_status["active"] is True

        stopped = await stop_task
        assert stopped.status == RunnerStatus.STOPPED.value
        assert proc.killed_count >= 1
        assert proc.wait_called_after_kill is True
        assert manager.get_status_dict()["running"] is False

    @pytest.mark.asyncio
    async def test_broadcast_fanout_concurrent_and_evicts_timed_out_socket(self, monkeypatch):
        """Finding 5: slow WebSocket cannot block healthy clients and is evicted on timeout."""
        monkeypatch.setattr(runner_manager_module, "WS_SEND_TIMEOUT_SECONDS", 0.08)
        manager = GameRunnerManager()

        healthy_received: list[dict] = []
        healthy_ws = MagicMock()

        async def healthy_send(msg):
            healthy_received.append(msg)

        healthy_ws.send_json = healthy_send

        hung_ws = MagicMock()

        async def hung_send(_msg):
            await asyncio.sleep(5.0)

        hung_ws.send_json = hung_send

        manager.register_websocket(hung_ws)
        manager.register_websocket(healthy_ws)

        t0 = time.monotonic()
        await manager._broadcast_json({"type": "log", "data": {"line": "hello"}})
        elapsed = time.monotonic() - t0

        assert elapsed < 1.0
        assert healthy_received == [{"type": "log", "data": {"line": "hello"}}]
        assert healthy_ws in manager.connected_websockets
        assert hung_ws not in manager.connected_websockets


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
    async def test_hub_broadcast_concurrent_evicts_slow_socket_and_bounds_close(self, monkeypatch):
        """Finding 5: hub.broadcast_to_game fans out concurrently and hub.connect bounds close()."""
        monkeypatch.setattr(hub_module, "WS_SEND_TIMEOUT_SECONDS", 0.08)
        monkeypatch.setattr(hub_module, "WS_CLOSE_TIMEOUT_SECONDS", 0.08)

        hub = WebSocketHub()
        fast_ws = AsyncMock()
        slow_ws = AsyncMock()

        async def hang_send(_msg):
            await asyncio.sleep(5.0)

        async def hang_close():
            await asyncio.sleep(5.0)

        slow_ws.send_json.side_effect = hang_send
        slow_ws.close.side_effect = hang_close

        c_fast = GameConnection(websocket=fast_ws, player_id="p_fast", game_id="g_fanout")
        c_slow = GameConnection(websocket=slow_ws, player_id="p_slow", game_id="g_fanout")
        await hub.connect(c_fast)
        await hub.connect(c_slow)

        t0 = time.monotonic()
        await hub.broadcast_to_game("g_fanout", {"type": "game_event"})
        assert time.monotonic() - t0 < 1.0
        fast_ws.send_json.assert_awaited_once_with({"type": "game_event"})
        assert "p_fast" in hub.connections["g_fanout"]
        assert "p_slow" not in hub.connections["g_fanout"]

        # Reconnect with a hung old_conn.close() must complete promptly
        hung_old = AsyncMock()
        hung_old.close.side_effect = hang_close
        fresh_new = AsyncMock()
        await hub.connect(GameConnection(websocket=hung_old, player_id="p_rec", game_id="g_fanout"))
        t1 = time.monotonic()
        await hub.connect(GameConnection(websocket=fresh_new, player_id="p_rec", game_id="g_fanout"))
        assert time.monotonic() - t1 < 1.0
        assert hub.connections["g_fanout"]["p_rec"].websocket is fresh_new

    @pytest.mark.asyncio
    async def test_game_websocket_closed_starlette_socket_exits_without_spin(self):
        """Finding 2: server-closed Starlette WebSocket raises RuntimeError on receive_json;
        game_websocket MUST exit cleanly instead of infinite CPU spin.
        """
        reset_hub()
        token = ws_router.create_session("g_closed_ws", "p1", "Alice")
        sent_messages: list[dict] = []
        incoming_queue: asyncio.Queue[dict] = asyncio.Queue()
        await incoming_queue.put({"type": "websocket.connect"})

        async def receive():
            return await incoming_queue.get()

        async def send(msg: dict):
            sent_messages.append(msg)

        scope = {
            "type": "websocket",
            "path": "/ws/game/g_closed_ws",
            "headers": [],
            "query_string": f"token={token}".encode(),
        }
        ws = WebSocket(scope=scope, receive=receive, send=send)

        task = asyncio.create_task(ws_router.game_websocket(ws, "g_closed_ws", token))
        # Wait until accepted and initial waiting frame sent
        for _ in range(50):
            if any(m.get("type") == "websocket.send" for m in sent_messages):
                break
            await asyncio.sleep(0.01)

        # Simulate reconnect closing this Starlette WebSocket, then deliver disconnect/post-close
        await ws.close()
        await incoming_queue.put({"type": "websocket.disconnect", "code": 1000})

        # Must terminate rapidly (no RuntimeError spin!)
        await asyncio.wait_for(task, timeout=1.0)
        assert ws_router.get_hub().get_game_stats("g_closed_ws")["connected_players"] == 0

    @pytest.mark.asyncio
    async def test_game_websocket_rejects_non_dict_json_and_breaks_on_dead_send(self):
        """Finding 2: non-object JSON is safely rejected and broken error-send breaks loop."""
        reset_hub()
        token = ws_router.create_session("g_nondict", "p1", "Alice")

        # 1) Non-dict JSON sends clean error and does not crash
        client = TestClient(app)
        with client.websocket_connect(f"/ws/game/g_nondict?token={token}") as ws:
            waiting = ws.receive_json()
            assert waiting["type"] == "waiting"
            ws.send_json([1, 2, 3])
            err = ws.receive_json()
            assert err["type"] == "error"
            assert "JSON object" in err["error"]

        # 2) Exception on receive + failing send_json exits loop immediately
        fake_ws = AsyncMock()
        fake_ws.receive_json.side_effect = ValueError("corrupt frame")
        # First send_json is the initial "waiting" payload; second (inside except) fails
        fake_ws.send_json.side_effect = [None, ConnectionResetError("broken pipe")]
        await asyncio.wait_for(
            ws_router.game_websocket(fake_ws, "g_nondict", token),
            timeout=1.0,
        )
        assert fake_ws.receive_json.await_count == 1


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


def test_import_game_sanitizes_long_and_nul_filenames_without_leaking_tempdirs(monkeypatch):
    """Finding 7: 300-char and NUL-byte filenames must neither crash in finally nor leak temp dirs."""
    seen_paths: list[Path] = []

    async def fake_migrate(path: Path) -> str:
        seen_paths.append(path)
        assert path.exists()
        assert "\x00" not in path.name
        assert len(path.name) <= 105
        return path.stem

    monkeypatch.setattr(games_router.db, "migrate_json_to_db", fake_migrate)

    tmp_root = Path(tempfile.gettempdir())
    before_dirs = {p.name for p in tmp_root.glob("traitorsim_import_*")}

    client = TestClient(app)

    # 1) 300-char filename
    long_name = ("a" * 300) + ".json"
    r1 = client.post(
        "/api/games/import",
        files={"file": (long_name, b'{"game_id": "x"}', "application/json")},
    )
    assert r1.status_code == 200
    assert len(r1.json()["id"]) == 100

    # 2) NUL-byte + path traversal filename
    nul_name = "../../evil\x00name.json"
    r2 = client.post(
        "/api/games/import",
        files={"file": (nul_name, b'{"game_id": "y"}', "application/json")},
    )
    assert r2.status_code == 200
    assert "\x00" not in r2.json()["id"]
    assert "/" not in r2.json()["id"]

    # 3) Failed migration still cleans up temp dir cleanly
    async def failing_migrate(_path: Path) -> str:
        raise ValueError("bad json schema")

    monkeypatch.setattr(games_router.db, "migrate_json_to_db", failing_migrate)
    r3 = client.post(
        "/api/games/import",
        files={"file": (("b" * 300) + ".json", b"{}", "application/json")},
    )
    assert r3.status_code == 500

    after_dirs = {p.name for p in tmp_root.glob("traitorsim_import_*")}
    assert after_dirs == before_dirs
    for p in seen_paths:
        assert not p.exists()
        assert not p.parent.exists()

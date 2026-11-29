"""Single-owner lifecycle state machine and manager for subprocess game runs.

Replaces module-level mutable globals in ``routers/runner.py`` with:
- Explicit ``RunnerStatus`` enum and finite ``VALID_RUNNER_TRANSITIONS`` table
- Monotonic ``generation`` fence preventing stale tasks from overwriting newer runs
- ``asyncio.Lock`` serializing all lifecycle transitions
- Local process handle ownership so ``stop()`` cannot null out an awaited process
- Bounded log ring buffer (``deque(maxlen=MAX_LOG_LINES)``)
- Safe ``set[WebSocket]`` client tracking with ``discard()``

Formally modeled in ``formal/tla/GameRunnerLifecycle.tla`` and exported to
Lean 4 via ``scripts/export_state_tables.py``.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import logging
import os
from pathlib import Path
import re
import signal
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Set, Tuple

from fastapi import WebSocket

logger = logging.getLogger(__name__)

MAX_LOG_LINES = 2000
STOP_GRACE_SECONDS = 5.0
KILL_REAP_TIMEOUT_SECONDS = 2.0
WS_SEND_TIMEOUT_SECONDS = 2.0


class RunnerStatus(str, Enum):
    """Explicit lifecycle states for a simulation runner session."""

    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


ACTIVE_RUNNER_STATUSES: Tuple[RunnerStatus, ...] = (
    RunnerStatus.STARTING,
    RunnerStatus.RUNNING,
    RunnerStatus.STOPPING,
)

TERMINAL_RUNNER_STATUSES: Tuple[RunnerStatus, ...] = (
    RunnerStatus.COMPLETED,
    RunnerStatus.FAILED,
    RunnerStatus.STOPPED,
)

# Canonical finite transition table exported directly to Lean 4.
VALID_RUNNER_TRANSITIONS: Dict[RunnerStatus, Tuple[RunnerStatus, ...]] = {
    RunnerStatus.IDLE: (RunnerStatus.STARTING,),
    RunnerStatus.STARTING: (
        RunnerStatus.RUNNING,
        RunnerStatus.STOPPING,
        RunnerStatus.FAILED,
    ),
    RunnerStatus.RUNNING: (
        RunnerStatus.STOPPING,
        RunnerStatus.COMPLETED,
        RunnerStatus.FAILED,
    ),
    RunnerStatus.STOPPING: (RunnerStatus.STOPPED, RunnerStatus.FAILED),
    RunnerStatus.COMPLETED: (RunnerStatus.STARTING,),
    RunnerStatus.FAILED: (RunnerStatus.STARTING,),
    RunnerStatus.STOPPED: (RunnerStatus.STARTING,),
}


class InvalidRunnerTransitionError(RuntimeError):
    """Raised on an illegal RunnerStatus transition."""

    def __init__(self, current: RunnerStatus, target: RunnerStatus) -> None:
        self.current = current
        self.target = target
        super().__init__(
            f"Invalid runner status transition: {current.value} -> {target.value}"
        )


def can_transition_runner_status(current: RunnerStatus, target: RunnerStatus) -> bool:
    """Return True iff ``current -> target`` is legal."""
    return target in VALID_RUNNER_TRANSITIONS.get(current, ())


def transition_runner_status(current: RunnerStatus, target: RunnerStatus) -> RunnerStatus:
    """Validate and return the next RunnerStatus."""
    if not can_transition_runner_status(current, target):
        raise InvalidRunnerTransitionError(current, target)
    return target


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class GameRun:
    """Represents one generation-tagged simulation run."""

    id: str
    status: str  # RunnerStatus.value for backward-compatible serialization
    started_at: str
    generation: int = 0
    ended_at: Optional[str] = None
    current_day: int = 0
    current_phase: str = ""
    alive_players: int = 0
    prize_pot: int = 0
    winner: Optional[str] = None
    error: Optional[str] = None
    log_lines: Deque[str] = field(default_factory=lambda: deque(maxlen=MAX_LOG_LINES))
    total_log_lines: int = 0

    def append_log(self, line: str) -> None:
        self.log_lines.append(line)
        self.total_log_lines += 1

    def to_status_payload(self, *, include_logs: bool = False) -> Dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "generation": self.generation,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "current_day": self.current_day,
            "current_phase": self.current_phase,
            "alive_players": self.alive_players,
            "prize_pot": self.prize_pot,
            "winner": self.winner,
            "error": self.error,
            "log_lines": list(self.log_lines) if include_logs else [],
            "log_line_count": self.total_log_lines,
        }


_SESSION_RE = re.compile(r"Event log session: (game_[0-9_]+)")
_DAY_RE = re.compile(r"DAY (\d+)")
_POT_RE = re.compile(r"Prize pot: [£$]?([\d,]+)")
_ALIVE_RE = re.compile(r"(\d+)\s*(?:players? remaining|alive)", re.IGNORECASE)


def parse_log_line_into_run(run: GameRun, line: str) -> None:
    """Pure log-line parser updating structured progress fields on ``run``."""
    m_sess = _SESSION_RE.search(line)
    if m_sess:
        run.id = m_sess.group(1)

    if "DAY " in line:
        match = _DAY_RE.search(line)
        if match:
            run.current_day = int(match.group(1))

    if "Breakfast Phase" in line:
        run.current_phase = "breakfast"
    elif "Mission Phase" in line:
        run.current_phase = "mission"
    elif "Social Phase" in line:
        run.current_phase = "social"
    elif "Round Table" in line:
        run.current_phase = "roundtable"
    elif "Turret Phase" in line:
        run.current_phase = "turret"

    if "Prize pot:" in line:
        match = _POT_RE.search(line)
        if match:
            run.prize_pot = int(match.group(1).replace(",", ""))

    if "WINNERS:" in line:
        if "TRAITOR" in line:
            run.winner = "TRAITORS"
        elif "FAITHFUL" in line:
            run.winner = "FAITHFUL"

    if "players remaining" in line.lower() or "alive:" in line.lower():
        match = _ALIVE_RE.search(line)
        if match:
            run.alive_players = int(match.group(1))


ProcessSpawner = Callable[[Any, GameRun], Awaitable[Any]]


class GameRunnerManager:
    """Single owner of game subprocess execution, status transitions, and WS streaming."""

    def __init__(self, spawner: Optional[ProcessSpawner] = None) -> None:
        self._lock = asyncio.Lock()
        self._generation: int = 0
        self._current_run: Optional[GameRun] = None
        self._process: Optional[Any] = None
        self._task: Optional[asyncio.Task[None]] = None
        self._websockets: Set[WebSocket] = set()
        self._spawner: ProcessSpawner = spawner or self._default_spawn_process

    @property
    def current_run(self) -> Optional[GameRun]:
        return self._current_run

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def connected_websockets(self) -> Set[WebSocket]:
        return self._websockets

    def is_active(self) -> bool:
        if self._current_run is None:
            return False
        return self._current_run.status in {s.value for s in ACTIVE_RUNNER_STATUSES}

    def get_status_dict(self) -> Dict[str, Any]:
        run = self._current_run
        if run is None:
            return {
                "running": False,
                "active": False,
                "game_id": None,
                "status": None,
                "current_day": 0,
                "current_phase": "",
                "alive_players": 0,
                "prize_pot": 0,
                "winner": None,
                "started_at": None,
                "log_line_count": 0,
            }
        active = self.is_active()
        return {
            "running": active,
            "active": active,
            "game_id": run.id,
            "status": run.status,
            "current_day": run.current_day,
            "current_phase": run.current_phase,
            "alive_players": run.alive_players,
            "prize_pot": run.prize_pot,
            "winner": run.winner,
            "started_at": run.started_at,
            "log_line_count": run.total_log_lines,
        }

    def register_websocket(self, ws: WebSocket) -> None:
        self._websockets.add(ws)

    def unregister_websocket(self, ws: WebSocket) -> None:
        self._websockets.discard(ws)

    def reset_for_tests(self) -> None:
        """Reset all in-memory runner state (for isolated unit tests)."""
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
        self._process = None
        self._current_run = None
        self._websockets.clear()

    def _transition_locked(self, run: GameRun, target: RunnerStatus) -> None:
        """Apply validated status transition while holding ``self._lock``."""
        current_status = RunnerStatus(run.status)
        next_status = transition_runner_status(current_status, target)
        run.status = next_status.value

    async def start(self, request: Any) -> GameRun:
        """Start a new simulation run, rejecting concurrent starts."""
        async with self._lock:
            current_status = (
                RunnerStatus(self._current_run.status)
                if self._current_run is not None
                else RunnerStatus.IDLE
            )
            if not can_transition_runner_status(current_status, RunnerStatus.STARTING):
                raise RuntimeError(
                    "A game is already running. Stop it first or wait for completion."
                )

            self._generation += 1
            gen = self._generation
            game_id = f"game_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            run = GameRun(
                id=game_id,
                status=RunnerStatus.STARTING.value,
                started_at=_utc_now_iso(),
                generation=gen,
            )
            self._current_run = run
            self._process = None
            self._task = asyncio.create_task(self._run_lifecycle(request, run, gen))

        logger.info("Starting game: %s (gen=%d)", run.id, run.generation)
        await self.broadcast_status()
        return run

    async def stop(self) -> GameRun:
        """Stop the active simulation run cleanly without race overwrites."""
        proc_to_terminate: Optional[Any] = None
        task_to_await: Optional[asyncio.Task[None]] = None

        async with self._lock:
            run = self._current_run
            if run is None or run.status not in (
                RunnerStatus.STARTING.value,
                RunnerStatus.RUNNING.value,
            ):
                raise LookupError("No game is currently running")

            self._transition_locked(run, RunnerStatus.STOPPING)
            proc_to_terminate = self._process
            task_to_await = self._task

            # If there is no active background task managing completion (e.g., synthetic state),
            # finalize STOPPING -> STOPPED immediately.
            if task_to_await is None or task_to_await.done():
                self._transition_locked(run, RunnerStatus.STOPPED)
                run.ended_at = _utc_now_iso()
                self._process = None

        if proc_to_terminate is not None:
            self._terminate_process(proc_to_terminate)

        if task_to_await is not None and not task_to_await.done():
            try:
                await asyncio.wait_for(asyncio.shield(task_to_await), timeout=STOP_GRACE_SECONDS)
            except asyncio.TimeoutError:
                if proc_to_terminate is not None:
                    self._kill_process(proc_to_terminate)
                    await self._reap_process(proc_to_terminate)
                task_to_await.cancel()
                try:
                    await task_to_await
                except asyncio.CancelledError:
                    pass
                async with self._lock:
                    if (
                        self._current_run is run
                        and run.status == RunnerStatus.STOPPING.value
                    ):
                        self._transition_locked(run, RunnerStatus.STOPPED)
                        run.ended_at = _utc_now_iso()
                        self._process = None

        await self.broadcast_status()
        return run

    def _signal_process_group(self, pid: int, sig: int) -> bool:
        """Signal child's process group only when isolated from our own process group."""
        try:
            pgid = os.getpgid(pid)
            if pgid != os.getpgrp():
                os.killpg(pgid, sig)
                return True
        except ProcessLookupError:
            return True
        except OSError:
            pass
        return False

    async def _reap_process(self, proc: Any) -> None:
        """Best-effort bounded wait to reap a killed subprocess and prevent zombies."""
        wait_fn = getattr(proc, "wait", None)
        if wait_fn is None:
            return
        try:
            await asyncio.wait_for(wait_fn(), timeout=KILL_REAP_TIMEOUT_SECONDS)
        except Exception:
            pass

    def _terminate_process(self, proc: Any) -> None:
        """Send SIGTERM to isolated process group, falling back to proc.terminate()."""
        try:
            pid = getattr(proc, "pid", None)
            if isinstance(pid, int) and pid > 0:
                if self._signal_process_group(pid, signal.SIGTERM):
                    return
            if hasattr(proc, "terminate"):
                proc.terminate()
        except Exception as exc:
            logger.error("Error terminating process: %s", exc)

    def _kill_process(self, proc: Any) -> None:
        """Force-kill stubborn subprocess without signalling our own process group."""
        try:
            pid = getattr(proc, "pid", None)
            if isinstance(pid, int) and pid > 0:
                if self._signal_process_group(pid, signal.SIGKILL):
                    return
            if hasattr(proc, "kill"):
                proc.kill()
        except Exception as exc:
            logger.error("Error killing process: %s", exc)

    async def _run_lifecycle(self, request: Any, run: GameRun, gen: int) -> None:
        """Execute one generation-fenced subprocess lifecycle."""
        proc: Optional[Any] = None
        try:
            proc = await self._spawner(request, run)

            # Generation & stop fence right after subprocess spawn completes:
            # If stop() arrived while STARTING (or a newer run started), immediately
            # terminate the just-spawned process so zero zombies can ever survive.
            should_abort = False
            async with self._lock:
                if (
                    self._current_run is not run
                    or self._generation != gen
                    or run.status != RunnerStatus.STARTING.value
                ):
                    should_abort = True
                else:
                    self._process = proc
                    self._transition_locked(run, RunnerStatus.RUNNING)

            if should_abort:
                self._terminate_process(proc)
                try:
                    await asyncio.wait_for(proc.wait(), timeout=STOP_GRACE_SECONDS)
                except Exception:
                    self._kill_process(proc)
                    await self._reap_process(proc)
                async with self._lock:
                    if (
                        self._current_run is run
                        and self._generation == gen
                        and run.status == RunnerStatus.STOPPING.value
                    ):
                        self._transition_locked(run, RunnerStatus.STOPPED)
                        run.ended_at = _utc_now_iso()
                        self._process = None
                await self.broadcast_status()
                return

            await self.broadcast_status()

            # Stream stdout using the LOCAL ``proc`` handle (never dereferencing
            # mutable shared ``self._process``).
            while proc.stdout is not None:
                line_bytes = await proc.stdout.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue

                async with self._lock:
                    if self._current_run is not run or self._generation != gen:
                        break
                    parse_log_line_into_run(run, line)
                    run.append_log(line)

                await self.broadcast_log(line)

            await proc.wait()
            exit_code = proc.returncode

            is_terminal_complete = False
            async with self._lock:
                if self._current_run is not run or self._generation != gen:
                    return
                if run.status == RunnerStatus.STOPPING.value:
                    self._transition_locked(run, RunnerStatus.STOPPED)
                elif exit_code == 0:
                    self._transition_locked(run, RunnerStatus.COMPLETED)
                    is_terminal_complete = True
                else:
                    self._transition_locked(run, RunnerStatus.FAILED)
                    run.error = f"Process exited with code {exit_code}"
                run.ended_at = _utc_now_iso()
                self._process = None

            await self.broadcast_status()
            if is_terminal_complete:
                await self._broadcast_json({"type": "complete", "data": run.to_status_payload()})
            logger.info("Game finished: %s (gen=%d, status=%s)", run.id, gen, run.status)

        except asyncio.CancelledError:
            if proc is not None and getattr(proc, "returncode", None) is None:
                self._kill_process(proc)
                await self._reap_process(proc)
            async with self._lock:
                if self._current_run is run and self._generation == gen:
                    if run.status == RunnerStatus.STOPPING.value:
                        self._transition_locked(run, RunnerStatus.STOPPED)
                    elif run.status in (RunnerStatus.STARTING.value, RunnerStatus.RUNNING.value):
                        self._transition_locked(run, RunnerStatus.STOPPING)
                        self._transition_locked(run, RunnerStatus.STOPPED)
                    run.ended_at = _utc_now_iso()
                    self._process = None
            raise

        except Exception as exc:
            logger.error("Game run error (gen=%d): %s", gen, exc)
            if proc is not None and getattr(proc, "returncode", None) is None:
                self._kill_process(proc)
                await self._reap_process(proc)
            async with self._lock:
                if self._current_run is not run or self._generation != gen:
                    return
                if run.status == RunnerStatus.STOPPING.value:
                    self._transition_locked(run, RunnerStatus.STOPPED)
                elif run.status in (RunnerStatus.STARTING.value, RunnerStatus.RUNNING.value):
                    self._transition_locked(run, RunnerStatus.FAILED)
                    run.error = str(exc)
                run.ended_at = _utc_now_iso()
                self._process = None
            await self.broadcast_status()

        finally:
            async with self._lock:
                if self._current_run is run and self._generation == gen:
                    self._process = None

    async def _default_spawn_process(self, request: Any, run: GameRun) -> asyncio.subprocess.Process:
        """Spawn the TraitorSim simulation subprocess."""
        project_root = None
        possible_paths = [
            Path("/app/traitorsim"),
            Path("/home/rkb/projects/TraitorSim"),
            Path.cwd().parent,
        ]
        for path in possible_paths:
            if (path / "src" / "traitorsim").exists():
                project_root = path
                break

        if not project_root:
            raise RuntimeError(
                "TraitorSim game engine not found. "
                "To run games, mount the TraitorSim project to /app/traitorsim or run locally."
            )

        logger.info("Using TraitorSim project root: %s", project_root)

        env_vars = []
        for key in ["GEMINI_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"]:
            if os.environ.get(key):
                env_vars.append(f'{key}="{os.environ[key]}"')

        env_vars.extend([
            'PATH="/usr/local/bin:/usr/bin:/bin"',
            'HOME="/home/gamerunner"',
            f'PYTHONPATH="{project_root}"',
            f'TRAITORSIM_SESSION_ID="{run.id}"',
            "PYTHONUNBUFFERED=1",
        ])
        env_str = " ".join(env_vars)

        game_cmd = f"cd {project_root} && export {env_str} && python3 -m src.traitorsim"
        cmd = ["su", "-c", game_cmd, "gamerunner"]

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"

        return await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(project_root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )

    async def _broadcast_json(self, message: Dict[str, Any]) -> None:
        clients = list(self._websockets)
        if not clients:
            return

        async def _send_one(ws: WebSocket) -> Optional[WebSocket]:
            try:
                await asyncio.wait_for(ws.send_json(message), timeout=WS_SEND_TIMEOUT_SECONDS)
                return None
            except Exception:
                return ws

        results = await asyncio.gather(
            *(_send_one(ws) for ws in clients),
            return_exceptions=True,
        )
        for ws, res in zip(clients, results):
            if res is not None:
                self._websockets.discard(ws)

    async def broadcast_status(self) -> None:
        run = self._current_run
        if run is None:
            return
        await self._broadcast_json({
            "type": "status",
            "data": run.to_status_payload(include_logs=False),
        })

    async def broadcast_log(self, line: str) -> None:
        await self._broadcast_json({
            "type": "log",
            "data": {"line": line},
        })


_runner_manager: Optional[GameRunnerManager] = None


def get_runner_manager() -> GameRunnerManager:
    global _runner_manager
    if _runner_manager is None:
        _runner_manager = GameRunnerManager()
    return _runner_manager


def reset_runner_manager() -> None:
    global _runner_manager
    if _runner_manager is not None:
        _runner_manager.reset_for_tests()
    _runner_manager = None

"""Game runner API endpoints - Start and monitor games via WebSocket.

This module provides:
- POST /run - Start a new game simulation
- GET /run/status - Get status of running game
- POST /run/stop - Stop a running game
- WebSocket /run/ws - Real-time log streaming
"""

import asyncio
import logging
import os
import signal
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, HTTPException
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from app.engine_paths import discover_engine_root

logger = logging.getLogger(__name__)

router = APIRouter()


@dataclass
class GameRun:
    """Represents a running game session."""

    id: str
    status: str  # 'starting', 'running', 'completed', 'failed', 'stopped'
    started_at: str
    ruleset_id: str = "uk_s3"
    num_players: int = 22
    num_traitors: int = 3
    seer_mission_day: int = 10
    ended_at: Optional[str] = None
    current_day: int = 0
    current_phase: str = ""
    alive_players: int = 0
    prize_pot: int = 0
    winner: Optional[str] = None
    error: Optional[str] = None
    log_lines: list = field(default_factory=list)


# Global state for current game run
_current_run: Optional[GameRun] = None
_process: Optional[asyncio.subprocess.Process] = None
_connected_websockets: list[WebSocket] = []


class RunGameRequest(BaseModel):
    """Request body for starting a new game."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    ruleset_id: str = Field(
        default="uk_s3",
        validation_alias=AliasChoices("ruleset_id", "rule_variant"),
    )
    num_players: int = 22
    num_traitors: int = 3
    seer_mission_day: int = Field(default=10, strict=True, ge=1)

    @model_validator(mode="after")
    def validate_authoritative_config(self) -> "RunGameRequest":
        validate_effective_config(
            self.ruleset_id,
            self.num_players,
            self.num_traitors,
            self.seer_mission_day,
        )
        return self


@dataclass(frozen=True)
class ProcessSpec:
    """Shell-free child process inputs."""

    argv: tuple[str, ...]
    cwd: str
    env: dict[str, str]


_ALLOWED_CREDENTIALS = (
    "GEMINI_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ZAI_API_KEY",
)


def validate_effective_config(
    ruleset_id: str,
    num_players: int,
    num_traitors: int,
    seer_mission_day: int,
) -> None:
    """Fail closed unless the request exactly names the sole frozen roster."""
    if ruleset_id != "uk_s3":
        raise ValueError(f"unknown ruleset: {ruleset_id!r}")
    if num_players != 22:
        raise ValueError("players for uk_s3 must be exactly 22")
    if num_traitors != 3:
        raise ValueError("traitors for uk_s3 must be exactly 3")
    if (
        not isinstance(seer_mission_day, int)
        or isinstance(seer_mission_day, bool)
        or not 1 <= seer_mission_day <= 20
    ):
        raise ValueError("Seer mission day must be an integer within game days 1-20")


def build_process_spec(
    project_root: Path,
    request: RunGameRequest,
    *,
    session_id: str,
    parent_env: Mapping[str, str],
) -> ProcessSpec:
    """Create an allowlisted environment and discrete argv for the production engine."""
    validate_effective_config(
        request.ruleset_id,
        request.num_players,
        request.num_traitors,
        request.seer_mission_day,
    )
    sessions_dir = parent_env.get("TRAITORSIM_SESSIONS_DIR") or str(
        project_root / "data" / "sessions"
    )
    traitorsim_reports_dir = (
        parent_env.get("TRAITORSIM_REPORTS_DIR")
        or parent_env.get("REPORTS_DIR")
        or str(project_root / "data" / "reports")
    )
    reports_dir = parent_env.get("REPORTS_DIR") or traitorsim_reports_dir
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": "/home/gamerunner",
        "PYTHONPATH": str(project_root / "src"),
        "TRAITORSIM_ENGINE_ROOT": str(project_root),
        "TRAITORSIM_SESSIONS_DIR": sessions_dir,
        "TRAITORSIM_REPORTS_DIR": traitorsim_reports_dir,
        "REPORTS_DIR": reports_dir,
        "TRAITORSIM_SESSION_ID": session_id,
        "PYTHONUNBUFFERED": "1",
    }
    for key in _ALLOWED_CREDENTIALS:
        value = parent_env.get(key)
        if value:
            env[key] = value

    # Absolute venv interpreter: sanitized child PATH deliberately omits
    # /opt/venv/bin (credential/env boundary). Bare python3 resolves to the
    # system interpreter and cannot import claude_agent_sdk from the image venv.
    argv = (
        "/usr/sbin/runuser",
        "--user",
        "gamerunner",
        "--preserve-environment",
        "--",
        "/opt/venv/bin/python3",
        "-m",
        "traitorsim",
        "--ruleset",
        request.ruleset_id,
        "--players",
        str(request.num_players),
        "--traitors",
        str(request.num_traitors),
        "--seer-mission-day",
        str(request.seer_mission_day),
    )
    return ProcessSpec(argv=argv, cwd=str(project_root), env=env)


class RunStatusResponse(BaseModel):
    """Response for game run status."""

    running: bool
    game_id: Optional[str] = None
    status: Optional[str] = None
    ruleset_id: Optional[str] = None
    num_players: Optional[int] = None
    num_traitors: Optional[int] = None
    seer_mission_day: Optional[int] = None
    current_day: int = 0
    current_phase: str = ""
    alive_players: int = 0
    prize_pot: int = 0
    winner: Optional[str] = None
    started_at: Optional[str] = None
    log_line_count: int = 0


@router.post("/run")
async def start_game(request: RunGameRequest):
    """Start a new game simulation.

    The game runs in the background. Use WebSocket /run/ws to stream logs
    or GET /run/status to poll for status.
    """
    global _current_run, _process

    validate_effective_config(
        request.ruleset_id,
        request.num_players,
        request.num_traitors,
        request.seer_mission_day,
    )
    # Detach execution and metadata from the caller-owned mutable model. This
    # validated snapshot is the one recorded and passed to the child builder.
    request = RunGameRequest.model_validate(request.model_dump())

    # Check if a game is already running
    if _current_run and _current_run.status in ("starting", "running"):
        raise HTTPException(
            status_code=409,
            detail="A game is already running. Stop it first or wait for completion.",
        )

    # Create new game run
    game_id = f"game_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    _current_run = GameRun(
        id=game_id,
        status="starting",
        started_at=datetime.now().isoformat(),
        ruleset_id=request.ruleset_id,
        num_players=request.num_players,
        num_traitors=request.num_traitors,
        seer_mission_day=request.seer_mission_day,
    )

    # Start game in background
    asyncio.create_task(_run_game_async(request))

    logger.info(f"Starting game: {game_id}")

    return {
        "game_id": game_id,
        "status": "starting",
        "ruleset_id": request.ruleset_id,
        "num_players": request.num_players,
        "num_traitors": request.num_traitors,
        "seer_mission_day": request.seer_mission_day,
        "message": "Game starting. Connect to WebSocket /api/games/run/ws for live updates.",
    }


@router.get("/run/status", response_model=RunStatusResponse)
async def get_run_status():
    """Get the status of the current or last game run."""
    if not _current_run:
        return RunStatusResponse(running=False)

    return RunStatusResponse(
        running=_current_run.status in ("starting", "running"),
        game_id=_current_run.id,
        status=_current_run.status,
        ruleset_id=_current_run.ruleset_id,
        num_players=_current_run.num_players,
        num_traitors=_current_run.num_traitors,
        seer_mission_day=_current_run.seer_mission_day,
        current_day=_current_run.current_day,
        current_phase=_current_run.current_phase,
        alive_players=_current_run.alive_players,
        prize_pot=_current_run.prize_pot,
        winner=_current_run.winner,
        started_at=_current_run.started_at,
        log_line_count=len(_current_run.log_lines),
    )


@router.post("/run/stop")
async def stop_game():
    """Stop the currently running game."""
    global _current_run, _process

    if not _current_run or _current_run.status not in ("starting", "running"):
        raise HTTPException(status_code=400, detail="No game is currently running")

    if _process:
        try:
            # Send SIGTERM to process group
            os.killpg(os.getpgid(_process.pid), signal.SIGTERM)
            _process = None
        except Exception as e:
            logger.error(f"Error stopping game: {e}")

    _current_run.status = "stopped"
    _current_run.ended_at = datetime.now().isoformat()

    await _broadcast_status()

    return {"status": "stopped", "game_id": _current_run.id}


@router.websocket("/run/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time game log streaming.

    Clients receive JSON messages with:
    - type: 'status' | 'log' | 'complete'
    - data: Relevant payload
    """
    await websocket.accept()
    _connected_websockets.append(websocket)
    logger.info(f"WebSocket client connected. Total: {len(_connected_websockets)}")

    try:
        # Send current status
        if _current_run:
            await websocket.send_json({"type": "status", "data": asdict(_current_run)})
            # Send existing log lines
            for line in _current_run.log_lines[-100:]:  # Last 100 lines
                await websocket.send_json({"type": "log", "data": {"line": line}})

        # Keep connection alive and handle incoming messages
        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
                # Handle ping/pong
                if data == "ping":
                    await websocket.send_text("pong")
            except asyncio.TimeoutError:
                # Send heartbeat
                await websocket.send_json({"type": "heartbeat"})

    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        if websocket in _connected_websockets:
            _connected_websockets.remove(websocket)


async def _run_game_async(request: RunGameRequest):
    """Run the game simulation in a subprocess."""
    global _current_run, _process

    try:
        request = RunGameRequest.model_validate(request.model_dump())
        expected_metadata = (
            request.ruleset_id,
            request.num_players,
            request.num_traitors,
            request.seer_mission_day,
        )
        if _current_run is None:
            raise ValueError("Run metadata is unavailable")
        actual_metadata = (
            _current_run.ruleset_id,
            _current_run.num_players,
            _current_run.num_traitors,
            _current_run.seer_mission_day,
        )
        if expected_metadata != actual_metadata:
            raise ValueError("Run metadata does not match validated execution config")
        project_root = discover_engine_root(cwd=Path.cwd())

        logger.info(f"Using TraitorSim project root: {project_root}")

        spec = build_process_spec(
            project_root,
            request,
            session_id=_current_run.id,
            parent_env=os.environ,
        )

        # Start a new process group without introducing a shell boundary.
        _process = await asyncio.create_subprocess_exec(
            *spec.argv,
            cwd=spec.cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=spec.env,
            start_new_session=True,
        )

        _current_run.status = "running"
        await _broadcast_status()

        # Stream output asynchronously (non-blocking)
        while True:
            line_bytes = await _process.stdout.readline()
            if not line_bytes:
                break  # EOF

            line = line_bytes.decode("utf-8", errors="replace").strip()
            if not line:
                continue

            # Parse line for game state
            _parse_log_line(line)

            # Store and broadcast
            _current_run.log_lines.append(line)
            await _broadcast_log(line)

        # Game completed
        await _process.wait()
        exit_code = _process.returncode
        _current_run.status = "completed" if exit_code == 0 else "failed"
        _current_run.ended_at = datetime.now().isoformat()

        if exit_code != 0:
            _current_run.error = f"Process exited with code {exit_code}"

        await _broadcast_status()
        logger.info(f"Game completed: {_current_run.id}, status: {_current_run.status}")

    except Exception as e:
        logger.error(f"Game run error: {e}")
        if _process and _process.returncode is None:
            try:
                _process.kill()
            except Exception:
                pass
        if _current_run:
            _current_run.status = "failed"
            _current_run.error = str(e)
            _current_run.ended_at = datetime.now().isoformat()
            await _broadcast_status()

    finally:
        _process = None


def _parse_log_line(line: str):
    """Parse a log line to extract game state information."""
    global _current_run

    if not _current_run:
        return

    import re

    m_sess = re.search(r"Event log session: (game_[0-9_]+)", line)
    if m_sess:
        _current_run.id = m_sess.group(1)

    # Day marker
    if "DAY " in line:
        import re

        match = re.search(r"DAY (\d+)", line)
        if match:
            _current_run.current_day = int(match.group(1))

    # Phase markers
    if "Breakfast Phase" in line:
        _current_run.current_phase = "breakfast"
    elif "Mission Phase" in line:
        _current_run.current_phase = "mission"
    elif "Social Phase" in line:
        _current_run.current_phase = "social"
    elif "Round Table" in line:
        _current_run.current_phase = "roundtable"
    elif "Turret Phase" in line:
        _current_run.current_phase = "turret"

    # Prize pot
    if "Prize pot:" in line:
        import re

        match = re.search(r"Prize pot: [£$]?([\d,]+)", line)
        if match:
            _current_run.prize_pot = int(match.group(1).replace(",", ""))

    # Accept only a resolved terminal winner marker. Unresolved timeout text
    # must never be classified as a winner.
    winner_match = re.search(r"WINNERS:\s*(TRAITORS|FAITHFULS?)\s*$", line)
    if winner_match:
        _current_run.winner = (
            "TRAITORS" if winner_match.group(1) == "TRAITORS" else "FAITHFUL"
        )

    # Alive players
    if "players remaining" in line.lower() or "alive:" in line.lower():
        import re

        match = re.search(r"(\d+)\s*(?:players? remaining|alive)", line, re.IGNORECASE)
        if match:
            _current_run.alive_players = int(match.group(1))


async def _broadcast_status():
    """Broadcast current game status to all connected WebSocket clients."""
    if not _current_run:
        return

    message = {"type": "status", "data": asdict(_current_run)}
    # Don't include full log_lines in status broadcasts
    message["data"]["log_lines"] = []
    message["data"]["log_line_count"] = len(_current_run.log_lines)

    disconnected = []
    for ws in _connected_websockets:
        try:
            await ws.send_json(message)
        except Exception:
            disconnected.append(ws)

    for ws in disconnected:
        _connected_websockets.remove(ws)


async def _broadcast_log(line: str):
    """Broadcast a log line to all connected WebSocket clients."""
    message = {"type": "log", "data": {"line": line}}

    disconnected = []
    for ws in _connected_websockets:
        try:
            await ws.send_json(message)
        except Exception:
            disconnected.append(ws)

    for ws in disconnected:
        _connected_websockets.remove(ws)

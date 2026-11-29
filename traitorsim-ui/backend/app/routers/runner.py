"""Game runner API endpoints - Start and monitor games via WebSocket.

Thin router delegating all lifecycle state transitions, process ownership,
generation fencing, and WebSocket fanout to ``GameRunnerManager``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from ..services.runner_manager import (
    GameRun,
    GameRunnerManager,
    RunnerStatus,
    get_runner_manager,
    parse_log_line_into_run,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class RunGameRequest(BaseModel):
    """Request body for starting a new game."""

    num_players: int = 22
    num_traitors: int = 3
    rule_variant: str = "uk"


class RunStatusResponse(BaseModel):
    """Response for game run status."""

    running: bool
    active: bool = False
    game_id: Optional[str] = None
    status: Optional[str] = None
    current_day: int = 0
    current_phase: str = ""
    alive_players: int = 0
    prize_pot: int = 0
    winner: Optional[str] = None
    started_at: Optional[str] = None
    log_line_count: int = 0


def _parse_log_line(line: str) -> None:
    """Backward-compatible wrapper delegating to runner manager's parser."""
    manager = get_runner_manager()
    if manager.current_run is not None:
        parse_log_line_into_run(manager.current_run, line)


@router.post("/run")
async def start_game(request: RunGameRequest):
    """Start a new game simulation."""
    manager = get_runner_manager()
    try:
        run = await manager.start(request)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    return {
        "game_id": run.id,
        "status": run.status,
        "generation": run.generation,
        "message": "Game starting. Connect to WebSocket /api/games/run/ws for live updates.",
    }


@router.get("/run/status", response_model=RunStatusResponse)
async def get_run_status():
    """Get the status of the current or last game run."""
    manager = get_runner_manager()
    return RunStatusResponse(**manager.get_status_dict())


@router.post("/run/stop")
async def stop_game():
    """Stop the currently running game."""
    manager = get_runner_manager()
    try:
        run = await manager.stop()
    except LookupError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {"status": run.status, "game_id": run.id, "generation": run.generation}


@router.websocket("/run/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time game log streaming."""
    manager = get_runner_manager()
    await websocket.accept()
    manager.register_websocket(websocket)
    logger.info("WebSocket client connected. Total: %d", len(manager.connected_websockets))

    try:
        run = manager.current_run
        if run is not None:
            await websocket.send_json({
                "type": "status",
                "data": run.to_status_payload(include_logs=False),
            })
            # Send recent log snapshot with generation tag so frontend can deduplicate
            recent_lines = list(run.log_lines)[-100:]
            for line in recent_lines:
                await websocket.send_json({
                    "type": "log",
                    "data": {"line": line, "replay": True, "generation": run.generation},
                })

        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
                if data == "ping":
                    await websocket.send_text("pong")
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "heartbeat"})

    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
    except Exception as exc:
        logger.error("WebSocket error: %s", exc)
    finally:
        manager.unregister_websocket(websocket)


__all__ = [
    "GameRun",
    "GameRunnerManager",
    "RunGameRequest",
    "RunStatusResponse",
    "RunnerStatus",
    "_parse_log_line",
    "get_runner_manager",
    "router",
]

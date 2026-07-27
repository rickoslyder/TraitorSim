"""Public v1 plus bounded, authenticated v2 projection/replay routes."""

import hashlib
import hmac
import json
import logging
import os
import re
import stat
import sys
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Query

try:
    from app.engine_paths import discover_engine_root
except ModuleNotFoundError as exc:
    if exc.name != "app":
        raise
    backend_root = Path(__file__).resolve().parents[2]
    if str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))
    from app.engine_paths import discover_engine_root

logger = logging.getLogger(__name__)
router = APIRouter()
SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
VIEWER_ID_PATTERN = SESSION_ID_PATTERN
PRIVATE_MODES = frozenset({"contestant", "traitor_team", "audience"})
ALL_MODES = frozenset({"public", *PRIVATE_MODES})
MAX_REPLAY_LIMIT = 100
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_AUTH_BYTES = 64 * 1024


def _import_projection_support():
    root = discover_engine_root(cwd=Path.cwd())
    source_root = root / "src"
    if str(source_root) not in sys.path:
        sys.path.insert(0, str(source_root))
    from traitorsim.events.projection import (
        build_world_projection,
        build_world_projection_v2,
    )
    from traitorsim.events.replay import (
        ReplayIntegrityError,
        ReplayValidationError,
        load_canonical,
        project_replay,
    )

    return (
        build_world_projection,
        build_world_projection_v2,
        load_canonical,
        project_replay,
        ReplayIntegrityError,
        ReplayValidationError,
    )


def _import_projection_builder():
    """Legacy helper retained for direct v1 router tests."""
    return _import_projection_support()[0]


def _resolve_data_dirs() -> tuple:
    reports_dir = Path(
        os.environ.get("REPORTS_DIR")
        or os.environ.get("TRAITORSIM_REPORTS_DIR")
        or "/app/reports"
    )
    sessions_env = os.environ.get("TRAITORSIM_SESSIONS_DIR") or os.environ.get(
        "SESSIONS_DIR"
    )
    sessions_dir = (
        Path(sessions_env)
        if sessions_env
        else discover_engine_root(cwd=Path.cwd()) / "data" / "sessions"
    )
    return reports_dir, sessions_dir


def _validate_identity(session_id: str, mode: str, viewer_id: Optional[str]) -> None:
    if SESSION_ID_PATTERN.fullmatch(session_id) is None:
        raise HTTPException(status_code=404, detail="Unknown session")
    if mode not in ALL_MODES:
        raise HTTPException(status_code=422, detail="Invalid projection mode")
    if mode == "public":
        if viewer_id is not None:
            raise HTTPException(status_code=422, detail="Public mode has no viewer")
        return
    if viewer_id is None or VIEWER_ID_PATTERN.fullmatch(viewer_id) is None:
        raise HTTPException(
            status_code=422, detail="Private mode requires a valid viewer"
        )


def _load_auth_file() -> list[dict]:
    configured = os.environ.get("TRAITORSIM_PROJECTION_AUTH_FILE")
    if not configured:
        raise HTTPException(status_code=503, detail="Private projection unavailable")
    path = Path(configured)
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        try:
            metadata = os.fstat(fd)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or stat.S_IMODE(metadata.st_mode) != 0o600
                or metadata.st_size <= 0
                or metadata.st_size > MAX_AUTH_BYTES
            ):
                raise OSError("insecure auth metadata")
            raw = os.read(fd, metadata.st_size + 1)
            if len(raw) != metadata.st_size:
                raise OSError("auth file changed during read")
        finally:
            os.close(fd)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or stat.S_IMODE(metadata.st_mode) != 0o600
        ):
            raise OSError("insecure auth metadata")
        if metadata.st_size <= 0 or metadata.st_size > MAX_AUTH_BYTES:
            raise OSError("invalid auth size")
        value = json.loads(raw)
        if not isinstance(value, dict) or set(value) != {
            "schema_version",
            "credentials",
        }:
            raise ValueError("invalid auth schema")
        if value["schema_version"] != "v1" or not isinstance(
            value["credentials"], list
        ):
            raise ValueError("invalid auth schema")
        credentials = []
        for item in value["credentials"]:
            if not isinstance(item, dict) or set(item) != {
                "token_sha256",
                "session_id",
                "viewer_id",
                "modes",
            }:
                raise ValueError("invalid credential")
            digest = item["token_sha256"]
            modes = item["modes"]
            if (
                not isinstance(digest, str)
                or re.fullmatch(r"[0-9a-f]{64}", digest) is None
                or SESSION_ID_PATTERN.fullmatch(item["session_id"] or "") is None
                or VIEWER_ID_PATTERN.fullmatch(item["viewer_id"] or "") is None
                or not isinstance(modes, list)
                or not modes
                or not set(modes) <= PRIVATE_MODES
                or ("audience" in modes and modes != ["audience"])
            ):
                raise ValueError("invalid credential")
            credentials.append(item)
        return credentials
    except HTTPException:
        raise
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(status_code=503, detail="Private projection unavailable")


def _authorize(
    authorization: Optional[str], session_id: str, mode: str, viewer_id: str
) -> None:
    credentials = _load_auth_file()
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer credential required")
    token = authorization[7:]
    if not token or len(token) > 4096:
        raise HTTPException(status_code=401, detail="Bearer credential required")
    supplied = hashlib.sha256(token.encode("utf-8")).hexdigest()
    authorized = False
    for credential in credentials:
        match = hmac.compare_digest(supplied, credential["token_sha256"])
        authorized |= bool(
            match
            and credential["session_id"] == session_id
            and credential["viewer_id"] == viewer_id
            and mode in credential["modes"]
        )
    if not authorized:
        # Both invalid credentials and valid-but-wrong scope reveal no private data.
        raise HTTPException(status_code=403, detail="Projection credential denied")


def _bounded_response(value: dict) -> dict:
    encoded = json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    if len(encoded.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise HTTPException(status_code=413, detail="Projection response exceeds limit")
    return value


@router.get("/{session_id}/projection/world")
async def get_world_projection(session_id: str):
    """Unchanged public WorldProjection v1 route."""
    if SESSION_ID_PATTERN.fullmatch(session_id) is None:
        raise HTTPException(status_code=404, detail=f"Unknown session: {session_id}")
    try:
        build_world_projection = _import_projection_builder()
    except ImportError as exc:
        logger.error("Core events package unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Projection service unavailable: core package not importable",
        )
    reports_dir, sessions_dir = _resolve_data_dirs()
    projection = build_world_projection(
        session_id, reports_dir=reports_dir, sessions_dir=sessions_dir
    )
    if projection is None:
        raise HTTPException(status_code=404, detail=f"Unknown session: {session_id}")
    return projection.model_dump(mode="json")


@router.get("/{session_id}/projection/world/v2")
async def get_world_projection_v2(
    session_id: str,
    mode: str = Query("public"),
    viewer_id: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None, alias="Authorization"),
):
    _validate_identity(session_id, mode, viewer_id)
    if mode != "public":
        _authorize(authorization, session_id, mode, viewer_id or "")
    try:
        support = _import_projection_support()
        _, builder, _, _, _, _ = support
        _, sessions_dir = _resolve_data_dirs()
        projection = builder(
            session_id, mode=mode, viewer_id=viewer_id, sessions_dir=sessions_dir
        )
        return _bounded_response(projection.model_dump(mode="json"))
    except ValueError:
        raise HTTPException(
            status_code=409, detail="Projection source failed validation"
        )
    except ImportError:
        raise HTTPException(status_code=503, detail="Projection service unavailable")


@router.get("/{session_id}/projection/replay")
async def get_replay_projection(
    session_id: str,
    mode: str = Query("public"),
    viewer_id: Optional[str] = Query(None),
    cursor: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=MAX_REPLAY_LIMIT),
    authorization: Optional[str] = Header(None, alias="Authorization"),
):
    _validate_identity(session_id, mode, viewer_id)
    if mode != "public":
        _authorize(authorization, session_id, mode, viewer_id or "")
    try:
        support = _import_projection_support()
        _, _, load_canonical, project_replay, _, _ = support
        _, sessions_dir = _resolve_data_dirs()
        path = sessions_dir / session_id / "canonical_replay.v2.jsonl"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Unknown session")
        records = load_canonical(path, session_id)
        selected = [item for item in records if item["sequence"] > cursor][:limit]
        events = project_replay(selected, mode=mode, viewer_id=viewer_id)
        next_cursor = events[-1]["sequence"] if events else cursor
        return _bounded_response(
            {
                "schema_version": "traitorsim.replay-page.v2",
                "session_id": session_id,
                "mode": mode,
                "viewer_id": viewer_id,
                "cursor": cursor,
                "next_cursor": next_cursor,
                "limit": limit,
                "events": events,
            }
        )
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(status_code=409, detail="Replay source failed validation")
    except ImportError:
        raise HTTPException(status_code=503, detail="Projection service unavailable")

"""Build WorldProjection snapshots from live game state or exported reports.

Resolution order for ``build_world_projection``:
1. Live/last snapshot: data/sessions/{session_id}/world_snapshot.json
   (written by EventBus during a running or completed game).
2. Completed report: {reports_dir}/{session_id}.json (the report filename
   stem IS the session_id — same convention the UI database uses).
"""

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .bus import HOST_SNAPSHOT_FILENAME, SNAPSHOT_FILENAME, default_sessions_dir
from .replay import (
    ReplayIntegrityError,
    ReplayValidationError,
    project_knowledge,
    read_regular_file,
    validate_host_snapshot,
)
from .schemas import (
    PlayerProjection,
    PlayerProjectionV2,
    ProjectionPhase,
    WorldProjection,
    WorldProjectionV2,
    location_for_phase,
    normalize_phase,
)

logger = logging.getLogger(__name__)


def default_reports_dir() -> Path:
    """Resolve the reports directory.

    Honors TRAITORSIM_REPORTS_DIR then REPORTS_DIR, falling back to
    <repo_root>/data/reports (where the engines actually write reports;
    the top-level reports/ dir is a legacy stub).
    """
    env = os.environ.get("TRAITORSIM_REPORTS_DIR") or os.environ.get("REPORTS_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / "data" / "reports"


def _player_projections(
    raw_players: Any, revealed_ids: Optional[set[str]] = None
) -> List[PlayerProjection]:
    """Normalize a report's players (dict keyed by id, or list) to projections.

    Report schemas have drifted across engine versions, so every field access
    is defensive. seat_index is the stable iteration order (insertion order
    for dicts, list order for lists).
    """
    if isinstance(raw_players, dict):
        entries = [dict(p, id=p.get("id", pid)) for pid, p in raw_players.items()]
    elif isinstance(raw_players, list):
        entries = list(raw_players)
    else:
        return []

    projections = []
    for seat, p in enumerate(entries):
        if not isinstance(p, dict):
            continue
        player_id = str(p.get("id", f"player_{seat:02d}"))
        role = (
            p.get("role")
            if not bool(p.get("alive", True))
            and (revealed_ids is None or player_id in revealed_ids)
            else None
        )
        projections.append(
            PlayerProjection(
                id=player_id,
                display_name=str(p.get("name", p.get("id", f"Player {seat + 1}"))),
                alive=bool(p.get("alive", True)),
                seat_index=seat,
                role_visible=str(role).lower() if role else None,
            )
        )
    return projections


def _ruleset_projection_fields(ruleset: Any) -> Dict[str, Any]:
    """Additive, public ruleset descriptors (id/title/currency/fidelity label)."""
    if not ruleset:
        return {}
    return {
        key: ruleset.get(key)
        for key in (
            "ruleset_id",
            "ruleset_title",
            "ruleset_currency",
            "ruleset_fidelity",
            "ruleset_prize_beneficiary",
        )
        if key in ruleset
    }


def build_projection_from_state(
    game_state: Any, session_id: str, *, ruleset: Any = None, overlay: Any = None
) -> WorldProjection:
    """Project a live GameState (duck-typed; no core imports to avoid cycles).

    ``ruleset`` is the engine's ``ActiveRuleset.projection_fields()`` mapping;
    when omitted the ruleset fields stay null. ``overlay`` is the season
    overlay (``traitorsim.world.bible.load_overlay``); when given, the additive
    ``world`` staging block and finalist fire stations are filled.
    """
    world = None
    stations: Dict[str, int] = {}
    if overlay:
        from ..world.staging import fire_station_by_player, world_staging_projection

        world = world_staging_projection(overlay, game_state)
        stations = fire_station_by_player(game_state)
    phase = normalize_phase(getattr(game_state, "phase", None))
    revealed_ids = set(getattr(game_state, "publicly_revealed_role_ids", set()))
    players = [
        PlayerProjection(
            id=player.id,
            display_name=player.name,
            alive=bool(player.alive),
            seat_index=seat,
            role_visible=(
                None
                if player.alive or player.id not in revealed_ids
                else getattr(getattr(player, "role", None), "value", None)
            ),
            fire_station_index=stations.get(player.id),
        )
        for seat, player in enumerate(getattr(game_state, "players", []))
    ]
    return WorldProjection(
        session_id=session_id,
        day=int(getattr(game_state, "day", 1)),
        phase=phase,
        location_id=location_for_phase(phase),
        players=players,
        prize_pot=float(getattr(game_state, "prize_pot", 0.0)),
        alive_count=sum(1 for p in players if p.alive),
        world=world,
        **_ruleset_projection_fields(ruleset),
    )


def build_projection_from_report(
    report: Dict[str, Any], session_id: str
) -> WorldProjection:
    """Project an exported report JSON (a completed game)."""
    raw_phase = report.get("phase")
    if raw_phase is not None:
        phase = normalize_phase(raw_phase)
    elif report.get("winner"):
        phase = ProjectionPhase.ENDED
    else:
        # No explicit phase and no winner: fall back to the last event's phase.
        events = report.get("events") or []
        last_phase = (
            events[-1].get("phase") if events and isinstance(events[-1], dict) else None
        )
        phase = normalize_phase(last_phase) if last_phase else ProjectionPhase.ENDED

    raw_revealed = report.get("publicly_revealed_role_ids")
    revealed_ids = set(raw_revealed) if isinstance(raw_revealed, list) else None
    players = _player_projections(report.get("players"), revealed_ids)
    day = report.get("day") or report.get("total_days") or 1
    return WorldProjection(
        session_id=session_id,
        day=int(day),
        phase=phase,
        location_id=location_for_phase(phase),
        players=players,
        prize_pot=float(report.get("prize_pot") or 0.0),
        alive_count=sum(1 for p in players if p.alive),
    )


def load_report(
    session_id: str, reports_dir: Optional[Union[str, Path]] = None
) -> Optional[Dict[str, Any]]:
    """Load {reports_dir}/{session_id}.json, or None if absent/unreadable."""
    reports_dir = Path(reports_dir) if reports_dir else default_reports_dir()
    report_path = reports_dir / f"{session_id}.json"
    if not report_path.is_file():
        return None
    try:
        with open(report_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("Failed to load report %s: %s", report_path, exc)
        return None


def _load_snapshot(
    session_id: str, sessions_dir: Optional[Union[str, Path]] = None
) -> Optional[WorldProjection]:
    sessions_dir = Path(sessions_dir) if sessions_dir else default_sessions_dir()
    snapshot_path = sessions_dir / session_id / SNAPSHOT_FILENAME
    if not snapshot_path.is_file():
        return None
    try:
        with open(snapshot_path, "r", encoding="utf-8") as f:
            return WorldProjection.model_validate(json.load(f))
    except Exception as exc:
        logger.warning("Failed to load snapshot %s: %s", snapshot_path, exc)
        return None


def build_world_projection(
    session_id: str,
    reports_dir: Optional[Union[str, Path]] = None,
    sessions_dir: Optional[Union[str, Path]] = None,
) -> Optional[WorldProjection]:
    """Resolve a WorldProjection for a session, or None if unknown.

    Prefers the live snapshot (fresh for running games), then falls back to
    the completed report JSON.
    """
    snapshot = _load_snapshot(session_id, sessions_dir)
    if snapshot is not None:
        return snapshot

    report = load_report(session_id, reports_dir)
    if report is not None:
        return build_projection_from_report(report, session_id)

    return None


def build_world_projection_v2(
    session_id: str,
    *,
    mode: str = "public",
    viewer_id: Optional[str] = None,
    sessions_dir: Optional[Union[str, Path]] = None,
) -> WorldProjectionV2:
    """Build an allowlisted v2 POV; public mode can use public v1 sources."""
    if mode not in {"public", "contestant", "traitor_team", "audience"}:
        raise ReplayValidationError("Unknown projection mode")
    root = Path(sessions_dir) if sessions_dir else default_sessions_dir()
    host_path = root / session_id / HOST_SNAPSHOT_FILENAME
    try:
        host = validate_host_snapshot(
            json.loads(
                read_regular_file(host_path, required_mode=0o600, maximum=256 * 1024)
            ),
            session_id,
        )
    except (ReplayIntegrityError, OSError, ValueError, json.JSONDecodeError) as exc:
        if mode != "public":
            raise ReplayIntegrityError("Private host snapshot unavailable") from exc
        public = build_world_projection(session_id, sessions_dir=root)
        if public is None:
            raise ReplayIntegrityError("Public projection source unavailable") from exc
        players = [
            PlayerProjectionV2(
                id=player.id,
                display_name=player.display_name,
                alive=player.alive,
                seat_index=(
                    player.seat_index if player.seat_index is not None else seat
                ),
                role_visible=player.role_visible,
                shields=[],
                seer_knowledge=[],
            )
            for seat, player in enumerate(public.players)
        ]
        return WorldProjectionV2(
            session_id=session_id,
            mode="public",
            viewer_id=None,
            day=public.day,
            phase=public.phase,
            location_id=public.location_id,
            players=players,
            prize_pot=public.prize_pot,
            alive_count=sum(1 for player in players if player.alive),
        )
    except Exception as exc:
        raise ReplayIntegrityError("Private host snapshot unavailable") from exc
    knowledge = project_knowledge(host["knowledge"], mode=mode, viewer_id=viewer_id)
    shields_by_holder: Dict[str, list] = {}
    for grant in knowledge["shields"]:
        shield = dict(grant)
        holder_id = shield.pop("holder_id")
        shields_by_holder.setdefault(holder_id, []).append(shield)
    if mode == "audience":
        seer_by_holder = knowledge.get("seer_knowledge_by_holder", {})
    elif mode in {"contestant", "traitor_team"} and viewer_id is not None:
        seer_by_holder = {viewer_id: knowledge.get("seer_knowledge", [])}
    else:
        seer_by_holder = {}
    players = [
        PlayerProjectionV2(
            id=item["id"],
            display_name=item["display_name"],
            alive=item["alive"],
            seat_index=seat,
            role_visible=item["role_visible"],
            shields=shields_by_holder.get(item["id"], []),
            seer_knowledge=seer_by_holder.get(item["id"], []),
        )
        for seat, item in enumerate(knowledge["roster"])
    ]
    phase = normalize_phase(host["phase"])
    return WorldProjectionV2(
        session_id=session_id,
        mode=mode,
        viewer_id=viewer_id,
        day=host["day"],
        phase=phase,
        location_id=location_for_phase(phase),
        players=players,
        prize_pot=host["prize_pot"],
        alive_count=sum(1 for player in players if player.alive),
    )

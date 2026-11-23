"""Season staging (spatial canon) from the overlay, for the GM and the viewers.

The overlay's ``staging`` block (layer (b)) is the single source of the
castle's room layouts, Round Table, Turret and fire-of-truth staging. The GM
bible renders it as prose (``staging_markdown``); the public world projection
exposes it as data (``world_staging_projection``), so the 2D/3D viewers and
the GM read the same facts.

Fire stations are generated, not hand-placed: ``fire_stations(layout, n)``
lays out exactly ``n`` stations for the finalists, so a 3- or 5-player fire
never reuses a four-seat layout.

Concealment: the finale entry count is host-only (``finale.entry_count`` in
``mechanics_prose``). The projection therefore publishes stations only after
the finale has started, sized from the public ``initial_roster_ids``; before
that it carries the layout id and nothing that depends on the count.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional

STAGING_CANON_SOURCE = (
    "show-canon-v2 (traitors-show-spatial-canon-v2.md, 2026-07-29) and "
    "international-traitors-production-evidence-20260729.md"
)

# Presentation layouts the station generator can place. Ids follow the
# show-canon-v2 terminal layout packs.
CIRCLE_LAYOUTS = frozenset({"seated_fire_circle"})
ARC_LAYOUTS = frozenset({"standing_platform_arc", "manor_brazier_arc"})
FIRE_LAYOUTS = CIRCLE_LAYOUTS | ARC_LAYOUTS

# Canonical projection location ids (``events.schemas.PHASE_LOCATION_MAP``)
# plus the finale's fire site.
STAGING_ROOM_IDS = (
    "breakfast_hall",
    "castle_grounds",
    "drawing_room",
    "round_table",
    "traitors_turret",
    "fire_site",
)
ROOM_REQUIRED_KEYS = ("location_id", "label", "layout")
FIRE_REQUIRED_KEYS = ("layout_id", "participant_mode", "site", "host_position", "evidence")

# The host stands on a protected presentation axis (canon: "protected
# host/presentation axis"). Circle seats leave a gap of this many degrees
# around it; arcs face the host across the fire.
CIRCLE_HOST_GAP_DEG = 60.0
ARC_SPAN_DEG = 140.0


class StagingError(ValueError):
    """A shipped overlay's staging block is malformed."""


def validate_staging(staging: object, ruleset_id: str) -> Mapping[str, Any]:
    if not isinstance(staging, dict):
        raise StagingError(f"overlay {ruleset_id!r} staging must be an object")
    rooms = staging.get("rooms")
    if not isinstance(rooms, list) or not rooms:
        raise StagingError(f"overlay {ruleset_id!r} staging needs rooms")
    seen = []
    for room in rooms:
        if not isinstance(room, dict) or any(k not in room for k in ROOM_REQUIRED_KEYS):
            raise StagingError(f"overlay {ruleset_id!r} has an incomplete staging room")
        if room["location_id"] not in STAGING_ROOM_IDS:
            raise StagingError(
                f"overlay {ruleset_id!r} names unknown room {room['location_id']!r}"
            )
        seen.append(room["location_id"])
    if sorted(seen) != sorted(STAGING_ROOM_IDS):
        raise StagingError(f"overlay {ruleset_id!r} staging rooms must be {STAGING_ROOM_IDS}")
    fire = staging.get("fire")
    if not isinstance(fire, dict) or any(k not in fire for k in FIRE_REQUIRED_KEYS):
        raise StagingError(f"overlay {ruleset_id!r} fire staging is incomplete")
    if fire["layout_id"] not in FIRE_LAYOUTS:
        raise StagingError(f"overlay {ruleset_id!r} has unknown fire layout {fire['layout_id']!r}")
    if not staging.get("sources"):
        raise StagingError(f"overlay {ruleset_id!r} staging needs sources")
    return staging


def neutral_staging() -> Dict[str, Any]:
    """Staging for profiles without a shipped overlay (test fixtures)."""
    labels = {
        "breakfast_hall": "Breakfast Hall",
        "castle_grounds": "Castle Grounds",
        "drawing_room": "Drawing Room",
        "round_table": "Round Table Chamber",
        "traitors_turret": "Traitors' Turret",
        "fire_site": "Fire of Truth",
    }
    layouts = {
        "breakfast_hall": "long_table",
        "castle_grounds": "open_grounds",
        "drawing_room": "multi_cluster_social",
        "round_table": "radial_ring",
        "traitors_turret": "compact_cluster",
        "fire_site": "seated_fire_circle",
    }
    return {
        "rooms": [
            {"location_id": rid, "label": labels[rid], "layout": layouts[rid], "note": None}
            for rid in STAGING_ROOM_IDS
        ],
        "fire": {
            "layout_id": "seated_fire_circle",
            "participant_mode": "seated",
            "site": "a fire circle on the grounds",
            "host_position": "center_facing",
            "evidence": "neutral default",
        },
        "sources": [STAGING_CANON_SOURCE],
    }


def _round(value: float) -> float:
    rounded = round(value, 3)
    return 0.0 if rounded == 0 else rounded


def fire_stations(layout_id: str, count: int) -> List[Dict[str, float]]:
    """``count`` finalist stations around a fire at (0, 0), radius 1.

    The host stands at (0, -1) side of the fire (``host_position``); angle 270
    degrees. ``facing_deg`` points each station at the fire. Station order runs
    clockwise from the host's left.
    """
    if layout_id not in FIRE_LAYOUTS:
        raise StagingError(f"unknown fire layout {layout_id!r}")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise StagingError("fire station count must be a positive int")
    host_angle = 270.0
    if layout_id in CIRCLE_LAYOUTS:
        # Spread evenly over the circle minus the host gap.
        usable = 360.0 - CIRCLE_HOST_GAP_DEG
        start = host_angle - CIRCLE_HOST_GAP_DEG / 2.0
        step = usable / count
        angles = [start - step * (i + 0.5) for i in range(count)]
    else:
        # Shallow arc opposite the host, facing them across the fire.
        center = (host_angle + 180.0) % 360.0
        step = ARC_SPAN_DEG / max(count - 1, 1)
        first = center + ARC_SPAN_DEG / 2.0 if count > 1 else center
        angles = [first - step * i for i in range(count)]
    stations = []
    for index, angle in enumerate(angles):
        radians = math.radians(angle)
        stations.append(
            {
                "index": index,
                "x": _round(math.cos(radians)),
                "y": _round(math.sin(radians)),
                "facing_deg": _round((angle + 180.0) % 360.0),
            }
        )
    return stations


def _fire_started(game_state: Any) -> Optional[List[str]]:
    finale = getattr(game_state, "finale", None)
    status = getattr(getattr(finale, "status", None), "value", getattr(finale, "status", None))
    if finale is None or status in (None, "not_started"):
        return None
    roster = list(getattr(finale, "initial_roster_ids", []) or [])
    return roster or None


def fire_station_by_player(game_state: Any) -> Dict[str, int]:
    """Public station index per finalist, once the finale has started."""
    roster = _fire_started(game_state)
    return {pid: i for i, pid in enumerate(roster)} if roster else {}


def world_staging_projection(
    overlay: Mapping[str, Any], game_state: Any = None
) -> Dict[str, Any]:
    """Additive, public ``world`` block for the v1 world projection.

    Static presentation facts only (show, castle, rooms, fire layout). Fire
    stations appear once the finale has started, sized from its public roster.
    Never reads roles, teams, twist state or any host-only count.
    """
    staging = overlay.get("staging") or neutral_staging()
    location = overlay.get("location") or {}
    fire = staging["fire"]
    roster = _fire_started(game_state) if game_state is not None else None
    return {
        "ruleset_id": overlay.get("ruleset_id"),
        "show_title": overlay.get("show_title"),
        "location_name": location.get("name"),
        "location_region": location.get("region"),
        "host": overlay.get("host"),
        "rooms": [
            {
                "location_id": room["location_id"],
                "label": room["label"],
                "layout": room["layout"],
                "note": room.get("note"),
            }
            for room in staging["rooms"]
        ],
        "fire": {
            "layout_id": fire["layout_id"],
            "participant_mode": fire["participant_mode"],
            "site": fire["site"],
            "host_position": fire["host_position"],
            "stations": fire_stations(fire["layout_id"], len(roster)) if roster else None,
        },
    }


def staging_markdown(overlay: Mapping[str, Any], entry_count: Optional[int] = None) -> str:
    """GM-facing prose for the season staging (same facts as the projection)."""
    staging = overlay.get("staging") or neutral_staging()
    lines = [
        f"Spatial canon for {overlay.get('show_title')} at "
        f"{(overlay.get('location') or {}).get('name')}. The world projection "
        "publishes the same staging to the 2D/3D viewers.",
        "",
    ]
    for room in staging["rooms"]:
        note = f" {room['note']}" if room.get("note") else ""
        lines.append(f"- **{room['label']}** (`{room['location_id']}`, {room['layout']}).{note}")
    fire = staging["fire"]
    seats = f" with {entry_count} stations" if entry_count else ""
    lines += [
        "",
        f"Fire of Truth: `{fire['layout_id']}`{seats}, finalists {fire['participant_mode']}, "
        f"at {fire['site']}; host position {fire['host_position']}. "
        f"Evidence: {fire['evidence']}.",
        "",
        "Staging sources:",
    ]
    lines += [f"- {source}" for source in staging["sources"]]
    return "\n".join(lines)

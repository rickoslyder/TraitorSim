"""Disclosure projection: build a new public allowlist, never redact a raw dump."""

from .compiler import _require, validate_round
from .models import (
    Breakfast,
    DirectorFrame,
    DirectorRound,
    Identity,
    POV,
    PublicOutcome,
    PublicPlayer,
)

BANISHMENT_ROLE_MS = 34000
TARGET_LOCK_MS = 45000
BREAKFAST_REVEAL_MS = 62000


def project_frame(
    round: DirectorRound, pov: POV, time_ms: int, viewer_id: str | None = None
) -> DirectorFrame:
    """Return only the CURRENT slice; no future beat graph, private metadata or hash.

    Faithful is a public-information lens, not authenticated player knowledge.
    Traitor access additionally requires a verified living traitor viewer.
    The HTTP layer must separately authenticate authorization for POV selection.
    """
    _require(type(time_ms) is int and 0 <= time_ms <= 65000, "invalid time_ms")
    _require(pov in ("faithful", "traitor", "omniscient"), "invalid pov")
    r = validate_round(round)
    by_id = {p.id: p for p in r.players}
    _require(
        viewer_id is None or (type(viewer_id) is str and viewer_id in by_id),
        "invalid viewer",
    )
    if pov == "traitor":
        _require(
            viewer_id is not None
            and viewer_id in r.alive_at_start
            and by_id[viewer_id].role == "traitor",
            "verified living traitor viewer required",
        )
        _require(
            not (time_ms >= 30000 and viewer_id == r.banishment.player_id),
            "viewer no longer living",
        )
    beat = next(
        b
        for b in r.beats
        if b.start_ms <= time_ms < b.end_ms
        or (time_ms == 65000 and b.id == "breakfast")
    )
    public_eliminations = {e.player_id: e for e in r.prior_eliminations}
    if time_ms >= 30000:
        public_eliminations[r.banishment.player_id] = r.banishment
    if time_ms >= BREAKFAST_REVEAL_MS:
        public_eliminations[r.murder.player_id] = r.murder
    players = []
    for p in r.players:
        identity = Identity.model_validate(
            {k: getattr(p, k) for k in Identity.model_fields}
        )
        elimination = public_eliminations.get(p.id)
        role, role_source = None, None
        if pov == "omniscient" or (
            pov == "traitor" and p.role == "traitor" and p.id in r.alive_at_start
        ):
            role = p.role
            role_source = p.source_event_id if role is not None else None
        if elimination and (
            elimination != r.banishment or time_ms >= BANISHMENT_ROLE_MS
        ):
            if elimination.revealed_role is not None:
                role = elimination.revealed_role
                role_source = elimination.source_event_id
        players.append(
            PublicPlayer(
                **identity.model_dump(),
                state=elimination.kind if elimination else "alive",
                role=role,
                role_source_id=role_source,
                elimination_source_id=(
                    elimination.source_event_id if elimination else None
                ),
            )
        )
    messages = []
    if beat.id == "orientation":
        messages = ["Editorial seating and portrait layout"]
    elif beat.id == "deliberation":
        messages = ["Individual accusations not recorded"]
    elif beat.id == "turret":
        messages = [
            "Traitor discussion not recorded",
            "Murder candidate shortlist not recorded",
        ]
    breakfast = None
    if beat.id == "breakfast":
        candidates = [p for p in r.alive_at_start if p != r.banishment.player_id]
        if time_ms < BREAKFAST_REVEAL_MS:
            # Fixed balanced roster partition tree: roles/outcomes never choose
            # split points. Only group membership is deliberately disclosed.
            pending = candidates[:]
            step = sum(time_ms >= threshold for threshold in (54000, 58000))
            for _ in range(step):
                midpoint = len(pending) // 2
                if midpoint >= 2 and len(pending) - midpoint >= 2:
                    left, right = pending[:midpoint], pending[midpoint:]
                    pending = left if r.murder.player_id in left else right
            breakfast = Breakfast(
                pending_ids=pending,
                arrived_ids=[p for p in candidates if p not in pending],
                anonymous_staging_step=step,
                staging_note="Grouped order is synthesized to demonstrate uncertainty, NOT recorded chronology",
            )
        else:
            breakfast = Breakfast(
                pending_ids=[r.murder.player_id] if time_ms < 65000 else [],
                arrived_ids=[p for p in candidates if p != r.murder.player_id],
                anonymous_staging_step=3,
                staging_note="Grouped order is synthesized to demonstrate uncertainty, NOT recorded chronology",
            )
        messages = [breakfast.label]
    target_visible = time_ms >= BREAKFAST_REVEAL_MS or (
        pov in ("traitor", "omniscient") and time_ms >= TARGET_LOCK_MS
    )
    return DirectorFrame(
        session_id=r.session_id,
        day=r.day,
        time_ms=time_ms,
        pov=pov,
        phase=beat.id,
        scene_template=beat.scene_template,
        camera=beat.camera,
        scene_status=beat.status,
        players=players,
        messages=messages,
        vote=r.vote if time_ms >= 20000 else None,
        banishment=(
            PublicOutcome(
                player_id=r.banishment.player_id,
                source_event_id=r.banishment.source_event_id,
            )
            if time_ms >= 30000
            else None
        ),
        murder=(
            PublicOutcome(
                player_id=r.murder.player_id, source_event_id=r.murder.source_event_id
            )
            if target_visible
            else None
        ),
        breakfast=breakfast,
    )

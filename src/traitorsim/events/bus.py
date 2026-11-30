"""Public v1 event sink plus private deterministic replay persistence."""

import json
import logging
import os
import stat
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Union

from .replay import (
    GENESIS_HASH,
    ReplayIntegrityError,
    build_host_snapshot,
    canonical_json,
    capture_knowledge_snapshot,
    load_canonical,
    make_record,
)
from .schemas import EventType, GameEvent, WorldProjection

logger = logging.getLogger(__name__)

EVENTS_FILENAME = "events.jsonl"
SNAPSHOT_FILENAME = "world_snapshot.json"
CANONICAL_FILENAME = "canonical_replay.v2.jsonl"
HOST_SNAPSHOT_FILENAME = "host_world_snapshot.v2.json"
HOST_AUDIT_FILENAME = "host_audit.json"  # see events/host_audit.py


def default_sessions_dir() -> Path:
    env = os.environ.get("TRAITORSIM_SESSIONS_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / "data" / "sessions"


def generate_session_id() -> str:
    return datetime.now().strftime("game_%Y%m%d_%H%M%S")


def _atomic_private_write(path: Path, content: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    if path.exists() and (path.is_symlink() or not path.is_file()):
        raise OSError("unsafe private destination")
    fd = os.open(
        tmp,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(content)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short private file write")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _append(path: Path, content: bytes, mode: int) -> None:
    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0),
        mode,
    )
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("unsafe non-regular event path")
        if mode == 0o600:
            os.fchmod(fd, 0o600)
        view = memoryview(content)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short event log write")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


class EventBus:
    """Persist private canonical v2 first, then best-effort public v1 events."""

    def __init__(
        self,
        session_id: Optional[str] = None,
        base_dir: Optional[Union[str, Path]] = None,
    ):
        self.base_dir = Path(base_dir) if base_dir else default_sessions_dir()
        if session_id:
            self.session_id = session_id
            self.session_dir = self.base_dir / self.session_id
            if self.session_dir.is_symlink():
                raise OSError("unsafe session directory")
            self.session_dir.mkdir(parents=True, exist_ok=True)
        else:
            # Generated ids have one-second resolution; games started in the
            # same second must not share (and interleave) one directory.
            self.base_dir.mkdir(parents=True, exist_ok=True)
            base_id = generate_session_id()
            for attempt in range(1000):
                candidate = base_id if attempt == 0 else f"{base_id}_{attempt}"
                try:
                    (self.base_dir / candidate).mkdir()
                except FileExistsError:
                    continue
                self.session_id = candidate
                self.session_dir = self.base_dir / candidate
                break
            else:
                raise OSError("could not allocate a session directory")
        self.events_path = self.session_dir / EVENTS_FILENAME
        self.snapshot_path = self.session_dir / SNAPSHOT_FILENAME
        self.canonical_path = self.session_dir / CANONICAL_FILENAME
        self.host_snapshot_path = self.session_dir / HOST_SNAPSHOT_FILENAME
        self.host_audit_path = self.session_dir / HOST_AUDIT_FILENAME
        self._records = load_canonical(self.canonical_path, self.session_id)
        if self.events_path.exists():
            try:
                public_lines = self.events_path.read_bytes().splitlines()
                canonical_index = 0
                for line in public_lines:
                    event = GameEvent.model_validate_json(line)
                    matched = False
                    while canonical_index < len(self._records):
                        record = self._records[canonical_index]
                        canonical_index += 1
                        if (
                            event.session_id == record["session_id"]
                            and event.type.value == record["type"]
                            and event.day == record["day"]
                            and event.phase == record["phase"]
                            and event.payload == record["public_payload"]
                        ):
                            matched = True
                            break
                    if not matched:
                        raise ReplayIntegrityError(
                            "Public event has no corresponding canonical record"
                        )
            except ReplayIntegrityError:
                raise
            except Exception as exc:
                raise ReplayIntegrityError(
                    "Unable to validate public event correspondence"
                ) from exc
        self._next_sequence = len(self._records) + 1
        self._previous_hash = (
            self._records[-1]["hash"] if self._records else GENESIS_HASH
        )
        self._ordinals: dict[tuple[int, str], int] = {}
        for record in self._records:
            key = (record["day"], record["phase"])
            self._ordinals[key] = record["ordinal"]

    def emit(
        self,
        event_type: Union[EventType, str],
        day: int,
        phase: Any,
        payload: Optional[Dict[str, Any]] = None,
        *,
        knowledge: Optional[Mapping[str, Any]] = None,
        overlays: Optional[Mapping[str, Any]] = None,
    ) -> GameEvent:
        """Append canonical first, then its public-safe legacy v1 counterpart."""
        normalized_phase = str(getattr(phase, "value", phase))
        normalized_type = EventType(event_type)
        public_payload = dict(payload or {})
        if knowledge is None:
            # Compatibility for direct v1 EventBus users. The authoritative engine
            # always supplies a real emission-time snapshot.
            class EmptyState:
                players: list = []
                publicly_revealed_role_ids: set = set()
                seer_private_knowledge: dict = {}
                shield_grants: list = []

            knowledge = capture_knowledge_snapshot(EmptyState())
        key = (day, normalized_phase)
        ordinal = self._ordinals.get(key, 0) + 1
        record = make_record(
            session_id=self.session_id,
            sequence=self._next_sequence,
            day=day,
            phase=normalized_phase,
            ordinal=ordinal,
            event_type=normalized_type.value,
            public_payload=public_payload,
            overlays=overlays,
            knowledge=knowledge,
            previous_hash=self._previous_hash,
        )
        event = GameEvent(
            session_id=self.session_id,
            type=normalized_type,
            day=day,
            phase=normalized_phase,
            payload=public_payload,
        )
        _append(self.canonical_path, canonical_json(record) + b"\n", 0o600)
        # Deliberately only advance in-memory state after the canonical append.
        self._records.append(record)
        self._next_sequence += 1
        self._previous_hash = record["hash"]
        self._ordinals[key] = ordinal
        _append(
            self.events_path, event.model_dump_json().encode("utf-8") + b"\n", 0o644
        )
        return event

    def emit_once(
        self,
        event_type: Union[EventType, str],
        day: int,
        phase: Any,
        payload: Optional[Dict[str, Any]] = None,
        *,
        knowledge: Optional[Mapping[str, Any]] = None,
        overlays: Optional[Mapping[str, Any]] = None,
    ) -> GameEvent:
        """Publish one semantic event, recovering a canonical-only append."""
        normalized_phase = str(getattr(phase, "value", phase))
        normalized_type = EventType(event_type)
        public_payload = dict(payload or {})
        persisted = any(
            record["type"] == normalized_type.value
            and record["day"] == day
            and record["phase"] == normalized_phase
            and record["public_payload"] == public_payload
            for record in self._records
        )
        if not persisted:
            return self.emit(
                normalized_type,
                day,
                normalized_phase,
                public_payload,
                knowledge=knowledge,
                overlays=overlays,
            )

        event = GameEvent(
            session_id=self.session_id,
            type=normalized_type,
            day=day,
            phase=normalized_phase,
            payload=public_payload,
        )
        publicly_persisted = any(
            candidate.session_id == self.session_id
            and candidate.type is normalized_type
            and candidate.day == day
            and candidate.phase == normalized_phase
            and candidate.payload == public_payload
            for candidate in self.read_events(self.session_dir)
        )
        if not publicly_persisted:
            _append(
                self.events_path,
                event.model_dump_json().encode("utf-8") + b"\n",
                0o644,
            )
        return event

    def read_canonical(self) -> List[dict]:
        """Re-read and validate the complete chain; never return partial data."""
        return load_canonical(self.canonical_path, self.session_id)

    def write_snapshot(self, projection: WorldProjection) -> None:
        """Persist the byte/schema-compatible public v1 snapshot atomically."""
        tmp_path = self.snapshot_path.with_suffix(".json.tmp")
        if self.snapshot_path.exists() and (
            self.snapshot_path.is_symlink() or not self.snapshot_path.is_file()
        ):
            raise OSError("unsafe public snapshot destination")
        content = json.dumps(projection.model_dump(mode="json"), indent=2).encode()
        fd = os.open(
            tmp_path,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
            0o644,
        )
        try:
            os.write(fd, content)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp_path, self.snapshot_path)

    def write_snapshot_v1_public(self, game_state: Any) -> None:
        from .projection import build_projection_from_state

        self.write_snapshot(build_projection_from_state(game_state, self.session_id))

    def write_host_snapshot(self, game_state: Any) -> None:
        snapshot = build_host_snapshot(game_state, self.session_id)
        _atomic_private_write(self.host_snapshot_path, canonical_json(snapshot) + b"\n")

    def write_host_audit(self, game_state: Any, ruleset_identity: Any = None) -> None:
        """Host-only director-boundary audit (0600); never a public artifact."""
        from .host_audit import build_host_audit, encode_host_audit

        audit = build_host_audit(game_state, self.session_id, ruleset_identity)
        _atomic_private_write(self.host_audit_path, encode_host_audit(audit))

    @staticmethod
    def read_events(session_dir: Union[str, Path]) -> List[GameEvent]:
        """Legacy public reader retains its v1 malformed-line tolerance."""
        events_path = Path(session_dir) / EVENTS_FILENAME
        events: List[GameEvent] = []
        if not events_path.exists():
            return events
        with open(events_path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(GameEvent.model_validate_json(line))
                except Exception as exc:
                    logger.warning("Skipping malformed event line: %s", exc)
        return events

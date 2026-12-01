"""Private producer capture v1. No engine imports, persistence, or ambient authority."""

import hashlib
import json
import re
from dataclasses import dataclass

from .projection import canonical_json, project, validate_artifact

MAX_BYTES = 2 * 1024 * 1024
MAX_RECORDS = 1000
PHASES = {
    "initialization",
    "breakfast",
    "mission",
    "social",
    "round_table",
    "turret",
    "game_ended",
}
# Canon public events the producer records but does not treat as new authority.
CANON_METADATA_EVENTS = {
    "roundtable_statement",
    "ballot_round_published",
    "day_started",
    "finale_started",
    "finale_decision_round_published",
    "finale_ballot_round_published",
    "finalist_banished",
    "finale_ended",
    "finale_unresolved",
}
VOTE_COMPLETED_KEYS = {
    "votes",
    "vote_counts",
    "revote_triggered",
    "random_resolution",
    "resolution",
    "ballot_rounds",
    "public_vote_explanations",
}


class CaptureError(ValueError):
    """Intentionally non-secret diagnostic."""


def require(ok):
    if not ok:
        raise CaptureError("invalid producer capture")


def encode(value):
    return canonical_json(value).encode("ascii")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def _bounded(value, depth=0):
    require(depth <= 12)
    if type(value) is dict:
        require(len(value) <= 128)
        for k, v in value.items():
            require(type(k) is str and len(k) <= 80)
            _bounded(v, depth + 1)
    elif type(value) is list:
        require(len(value) <= MAX_RECORDS)
        for v in value:
            _bounded(v, depth + 1)
    elif type(value) is str:
        require(len(value) <= 1200)
    else:
        require(value is None or type(value) in (bool, int, float))


def load(raw):
    try:
        require(type(raw) is bytes and len(raw) <= MAX_BYTES)
        value = json.loads(
            raw, object_pairs_hook=_pairs, parse_constant=lambda _: require(False)
        )
        _bounded(value)
        return value
    except Exception:
        raise CaptureError("invalid producer capture") from None


def fields(value, keys):
    require(type(value) is dict and set(value) == set(keys.split()))


def integer(value, low=0, high=10000):
    require(type(value) is int and low <= value <= high)


def identifier(value):
    require(
        type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None
    )


def name(value):
    require(type(value) is str and 1 <= len(value) <= 80)


@dataclass(frozen=True)
class Compilation:
    """All fields private except views obtained with current_view()."""

    artifact: bytes
    provenance: bytes

    def current_view(self, cursor, view="public", viewer_id=None):
        mapping = json.loads(self.provenance)["boundaries"]
        integer(cursor, 0, len(mapping) - 1)
        result = project(json.loads(self.artifact), mapping[cursor], view, viewer_id)
        # Source/expansion position is host-private, unlike a contract CLI cursor.
        result.pop("through_seq")
        result["schema_version"] = "director.producer.view.v1"
        return result


def compile_capture(raw: bytes) -> Compilation:
    """Atomic strict parse/compile. Same bytes yield same artifact and provenance."""
    try:
        return _compile(raw)
    except Exception:
        raise CaptureError("invalid producer capture") from None


def _compile(raw):
    c = load(raw)
    fields(c, "schema_version session_id engine records")
    require(c["schema_version"] == "director.producer.v1")
    identifier(c["session_id"])
    require(c["engine"] in ("async", "containerized"))
    records = c["records"]
    require(type(records) is list and 1 <= len(records) <= MAX_RECORDS)
    events, boundaries, sources, coverage = [], [0], [], []
    roster, roles, role_ids, murders = {}, {}, {}, {}
    pending = None
    last_day = 0
    phase = None

    def add(kind, payload):
        eid = f"e{len(events) + 1}"
        events.append(
            dict(
                event_id=eid,
                session_id=c["session_id"],
                sequence=len(events) + 1,
                kind=kind,
                payload=payload,
            )
        )
        return eid

    def disclose(eid):
        add("disclosure", {"fact_id": eid, "audience": {"kind": "public"}})

    for ordinal, r in enumerate(records, 1):
        require(type(r) is dict)
        integer(r.get("ordinal"), 1, MAX_RECORDS)
        require(r["ordinal"] == ordinal)
        start = len(events)
        if r.get("kind") == "event":
            fields(r, "ordinal kind event sha256 initial_roles")
            e = r["event"]
            require(r["sha256"] == digest(encode(e)))
            fields(e, "session_id timestamp type day phase payload")
            require(e["session_id"] == c["session_id"])
            require(type(e["timestamp"]) is str and 1 <= len(e["timestamp"]) <= 80)
            integer(e["day"], 1)
            require(e["day"] >= last_day and e["phase"] in PHASES)
            last_day, phase = e["day"], e["phase"]
            k, p = e["type"], e["payload"]
            if k == "session_started":
                require(ordinal == 1 and phase == "initialization")
                fields(p, "players total_players num_traitors rule_set")
                integer(p["total_players"], 2, 64)
                integer(p["num_traitors"], 0, p["total_players"])
                require(p["rule_set"] in ("uk", "us", "australia", "canada", "custom"))
                require(
                    type(p["players"]) is list
                    and len(p["players"]) == p["total_players"]
                )
                facts = r["initial_roles"]
                require(type(facts) is list and len(facts) == p["total_players"])
                for player, fact in zip(p["players"], facts):
                    fields(player, "id name")
                    fields(fact, "id name role")
                    pid = player["id"]
                    identifier(pid)
                    name(player["name"])
                    require(
                        pid not in roster
                        and fact["id"] == pid
                        and fact["name"] == player["name"]
                    )
                    require(fact["role"] in ("traitor", "faithful"))
                    roster[pid], roles[pid] = player["name"], fact["role"]
                    disclose(add("join", {"player_id": pid, "name": player["name"]}))
                    role_ids[pid] = add(
                        "role", {"player_id": pid, "role": fact["role"]}
                    )
                require(
                    sum(v == "traitor" for v in roles.values()) == p["num_traitors"]
                )
            else:
                require(bool(roster) and r["initial_roles"] is None)
                if k in ("player_banished", "player_murdered"):
                    if k == "player_banished":
                        require(
                            phase == "round_table"
                            and type(p.get("role_revealed")) is bool
                            and {"player_id", "player_name", "role_revealed"} <= set(p)
                            <= {"player_id", "player_name", "role", "role_revealed"}
                        )
                    else:
                        fields(p, "player_id player_name")
                    pid = p["player_id"]
                    require(pid in roster and p["player_name"] == roster[pid])
                    if k == "player_banished":
                        if "role" in p:
                            require(p["role"] == roles[pid])
                        elif p["role_revealed"]:
                            require(False)
                        disclose(add("banishment", {"player_id": pid}))
                        if p["role_revealed"] and "role" in p:
                            disclose(role_ids[pid])
                    else:
                        require(phase in ("turret", "breakfast") and pending is None)
                        attempt = add("murder_attempt", {"player_id": pid})
                        resolution = add(
                            "murder_resolution",
                            {
                                "player_id": pid,
                                "attempt_id": attempt,
                                "outcome": "successful",
                            },
                        )
                        if phase == "breakfast":
                            # Canon publishes the murder at breakfast. That event is
                            # the reveal; there is no earlier private turret log line.
                            disclose(attempt)
                            disclose(resolution)
                        else:
                            murders[ordinal] = (pid, last_day, attempt, resolution)
                            pending = ordinal
                elif k == "phase_changed":
                    fields(p, "phase")
                    require(p["phase"] == phase)
                elif k == "day_started":
                    fields(p, "day")
                    integer(p["day"], 1)
                    require(p["day"] == last_day)
                elif k == "vote_completed":
                    require(
                        type(p) is dict
                        and {"votes", "vote_counts"} <= set(p) <= VOTE_COMPLETED_KEYS
                    )
                    require(
                        phase == "round_table"
                        and type(p["votes"]) is dict
                        and type(p["vote_counts"]) is dict
                    )
                    require(
                        set(p["votes"]) <= roster.keys()
                        and set(p["votes"].values()) <= roster.keys()
                        and set(p["vote_counts"]) <= roster.keys()
                    )
                    for count in p["vote_counts"].values():
                        integer(count, 1, 128)
                    if c["engine"] == "async":
                        require(
                            type(p["revote_triggered"]) is bool
                            and type(p["random_resolution"]) is bool
                        )
                elif k == "game_ended":
                    fields(p, "winner survivors prize_pot")
                    require(
                        phase == "game_ended" and p["winner"] in ("faithful", "traitor")
                    )
                    require(type(p["survivors"]) is list and len(p["survivors"]) <= 64)
                    require(all(v in roster.values() for v in p["survivors"]))
                    require(
                        type(p["prize_pot"]) in (int, float)
                        and 0 <= p["prize_pot"] <= 1e9
                    )
                elif k in CANON_METADATA_EVENTS:
                    require(type(p) is dict)
                else:
                    require(False)
            coverage.append(
                {
                    "ordinal": ordinal,
                    "kind": k,
                    "status": "normalized"
                    if len(events) > start
                    else "metadata-only; not authority",
                }
            )
        elif r.get("kind") == "murder_announced":
            fields(r, "ordinal kind source_ordinal player_id day")
            integer(r["source_ordinal"], 1, MAX_RECORDS)
            integer(r["day"], 1)
            require(r["source_ordinal"] == pending and phase == "breakfast")
            pid, day, attempt, resolution = murders[pending]
            require(r["player_id"] == pid and r["day"] == last_day and last_day > day)
            disclose(attempt)
            disclose(resolution)
            pending = None
            coverage.append(
                {"ordinal": ordinal, "kind": "murder_announced", "status": "normalized"}
            )
        else:
            require(False)
        boundaries.append(len(events))
        sources.append(
            {"ordinal": ordinal, "sequences": list(range(start + 1, len(events) + 1))}
        )
    artifact = validate_artifact(
        dict(
            schema_version="director.contract.v1",
            label="normalized authority",
            session_id=c["session_id"],
            possible_players=list(roster),
            endgame_rule="unanimous_or_two",
            events=events,
        )
    )
    return Compilation(
        encode(artifact.model_dump()),
        encode(
            {
                "capture_sha256": digest(raw),
                "boundaries": boundaries,
                "sources": sources,
                "coverage": coverage,
                "lifecycle": "partial; legacy finale not normalized",
                "self_role_policy": "none",
            }
        ),
    )


class Recorder:
    """In-memory owned snapshots. Export always revalidates; failure is sticky."""

    def __init__(self, session_id: str, engine: str):
        self._session_id = session_id
        self._engine = engine
        self._records = ()
        self._failed = False
        self._pending = None

    def fail(self):
        self._failed = True

    def _append(self, record):
        require(not self._failed)
        record["ordinal"] = len(self._records) + 1
        candidate = self._records + (encode(record),)
        raw = self._bytes(candidate)
        compile_capture(raw)
        self._records = candidate
        return record["ordinal"]

    def record(self, event, initial_roles=None):
        try:
            # Reject injected source fields rather than trust a lossy serializer.
            fields(event.__dict__, "session_id timestamp type day phase payload")
            require(not event.model_extra)
            # Serializing immediately takes ownership; never retain a GameEvent/state.
            e = json.loads(event.model_dump_json())
            ordinal = self._append(
                dict(
                    kind="event",
                    event=e,
                    sha256=digest(encode(e)),
                    initial_roles=initial_roles,
                )
            )
            if e["type"] == "player_murdered":
                self._pending = (
                    ordinal,
                    e["payload"]["player_id"],
                    e["payload"]["player_name"],
                    e["day"],
                )
        except Exception:
            self.fail()
            raise CaptureError("invalid producer capture") from None

    def announcement_token(self, victim_name, day):
        if self._pending is None:
            return None
        require(not self._failed)
        ordinal, pid, expected_name, source_day = self._pending
        require(victim_name == expected_name and type(day) is int and day > source_day)
        return ordinal, pid, day

    def announced(self, token):
        try:
            if token is None:
                return
            ordinal, pid, day = token
            require(self._pending is not None and self._pending[:2] == (ordinal, pid))
            self._append(
                dict(
                    kind="murder_announced",
                    source_ordinal=ordinal,
                    player_id=pid,
                    day=day,
                )
            )
            self._pending = None
        except Exception:
            self.fail()
            raise CaptureError("invalid producer capture") from None

    def _bytes(self, records):
        return encode(
            dict(
                schema_version="director.producer.v1",
                session_id=self._session_id,
                engine=self._engine,
                records=[json.loads(r) for r in records],
            )
        )

    def export(self) -> bytes:
        try:
            require(not self._failed)
            raw = self._bytes(self._records)
            compile_capture(raw)
            return raw
        except Exception:
            self.fail()
            raise CaptureError("invalid producer capture") from None


def capture_failed(engine):
    recorder = getattr(engine, "director_recorder", None)
    if recorder is not None:
        engine._director_capture_failed = True
        try:
            recorder.fail()
        except Exception:
            pass


def capture_event(engine, event):
    recorder = getattr(engine, "director_recorder", None)
    if recorder is None:
        return
    try:
        require(not getattr(engine, "_director_capture_failed", False))
        roles = None
        if event.type.value == "session_started":
            roles = [
                {"id": p.id, "name": p.name, "role": p.role.value}
                for p in engine.game_state.players
            ]
        recorder.record(event, roles)
    except Exception:
        capture_failed(engine)


def announcement_token(engine):
    recorder = getattr(engine, "director_recorder", None)
    if recorder is None:
        return None
    try:
        return recorder.announcement_token(
            engine.game_state.last_murder_victim, engine.game_state.day
        )
    except Exception:
        capture_failed(engine)
        return None


def capture_announced(engine, token):
    recorder = getattr(engine, "director_recorder", None)
    if recorder is not None:
        try:
            recorder.announced(token)
        except Exception:
            capture_failed(engine)

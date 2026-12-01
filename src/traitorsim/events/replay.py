"""Deterministic integrity-checked replay v2 and historical knowledge projection."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import stat
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from .schemas import EventType

REPLAY_SCHEMA_VERSION = "traitorsim.replay.v2"
KNOWLEDGE_SCHEMA_VERSION = "traitorsim.knowledge.v2"
HOST_SNAPSHOT_SCHEMA_VERSION = "traitorsim.host-world.v2"
GENESIS_HASH = "0" * 64
MAX_CANONICAL_BYTES = 256 * 1024
MAX_PAYLOAD_BYTES = 64 * 1024
MAX_OVERLAY_BYTES = 64 * 1024
MAX_EVENTS = 10_000
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
MODES = frozenset({"public", "contestant", "traitor_team", "audience"})
OVERLAY_NAMES = frozenset({"contestant", "traitor_team", "audience"})
PROTECTED_FIELDS = frozenset(
    {
        "schema_version",
        "session_id",
        "event_id",
        "sequence",
        "day",
        "phase",
        "ordinal",
        "type",
        "previous_hash",
        "hash",
        "knowledge",
        "payload",
    }
)
SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "bearer",
        "password",
        "secret",
        "credential",
        "credentials",
        "api_key",
        "token",
        "access_token",
        "prompt",
        "prompts",
        "reasoning",
        "context",
        "action_context",
        "authority",
        "target_authority",
        "capability",
        "active_action_authority",
        "finale_action_authority",
        "recruitment_directives",
        "recruitment_directive",
        "seer_directives",
        "seer_directive",
        "finale_directive",
        "seer_private_knowledge",
        "private_reveal_result",
        "reveal_result",
        "directive_id",
        "pending_murder_reveal_player_id",
    }
)
PHASES = frozenset(
    {
        "initialization",
        "breakfast",
        "mission",
        "social",
        "round_table",
        "turret",
        "final_firepit",
        "game_ended",
        "ended",
    }
)
ROLES = frozenset({"faithful", "traitor"})
EVENT_TOP_LEVEL = {
    "session_started": frozenset(
        {"players", "total_players", "num_traitors", "rule_set"}
    ),
    "day_started": frozenset({"day"}),
    "phase_changed": frozenset({"phase"}),
    "player_banished": frozenset({"player_id", "player_name", "role", "role_revealed"}),
    "player_murdered": frozenset({"player_id", "player_name"}),
    "ballot_round_published": frozenset({"ballot_round"}),
    "vote_completed": frozenset(
        {
            "votes",
            "vote_counts",
            "revote_triggered",
            "random_resolution",
            "resolution",
            "ballot_rounds",
            "public_vote_explanations",
        }
    ),
    "game_ended": frozenset({"winner", "survivors", "prize_pot"}),
    "finale_started": frozenset({"entry_day", "initial_roster_ids"}),
    "finale_decision_round_published": frozenset({"decision_round"}),
    "finale_ballot_round_published": frozenset({"ballot_round"}),
    "finalist_banished": frozenset({"player_id", "player_name", "role_revealed"}),
    "finale_ended": frozenset({"terminal_condition", "winner"}),
    "finale_unresolved": frozenset({"winner", "reason"}),
    "mission_completed": frozenset(
        {
            "mission_name",
            "succeeded",
            "earnings",
            "prize_pot",
            "participant_ids",
            "public_shield_holder_ids",
        }
    ),
    "roundtable_statement": frozenset(
        {
            "statement_id",
            "stage",
            "speaker_id",
            "speaker_name",
            "subject_id",
            "subject_name",
            "text",
            "responds_to_statement_ids",
        }
    ),
}
PUBLIC_NESTED_KEYS = frozenset(
    {
        "id",
        "name",
        "day",
        "stable_round_id",
        "round_id",
        "round_type",
        "eligible_voter_ids",
        "eligible_target_ids",
        "ballots",
        "tally",
        "public_explanations",
        "initial_tied_ids",
        "runoff_still_tied_ids",
        "resolution",
        "voter_id",
        "voter_name",
        "target_id",
        "target_name",
        "speaker_id",
        "speaker_name",
        "subject_id",
        "subject_name",
        "statement_id",
        "stage",
        "text",
        "responds_to_statement_ids",
        "sequence_index",
        "explanation",
        "is_revote",
        "revote_triggered",
        "random_resolution",
        "tied_names",
        "resolution_type",
        "draw",
        "algorithm",
        "digest",
        "candidate_order",
        "selected_index",
        "selected_id",
        "finale_round",
        "subround",
        "highest_tied_ids",
        "canonical_input",
        "index",
        "allowed_options",
        "decisions",
        "decision",
    }
)


class ReplayError(ValueError):
    """Base class for safe replay failures."""


class ReplayValidationError(ReplayError):
    """Input or projection request violates the closed replay contract."""


class ReplayIntegrityError(ReplayError):
    """Persisted replay or host state failed integrity validation."""


def _validate_json_value(value: Any, depth: int = 0) -> None:
    if depth > 20:
        raise ReplayValidationError("JSON nesting exceeds replay limit")
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, int) and not isinstance(value, bool):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ReplayValidationError("Replay JSON requires finite numbers")
        return
    if isinstance(value, list):
        for item in value:
            _validate_json_value(item, depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ReplayValidationError("Replay JSON object keys must be strings")
            _validate_json_value(item, depth + 1)
        return
    raise ReplayValidationError("Replay content must be JSON-safe")


def canonical_json(value: Any) -> bytes:
    """Serialize JSON using the stable RFC-8259-compatible C1 byte form."""
    _validate_json_value(value)
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ReplayValidationError("Unable to canonicalize replay content") from exc


def read_regular_file(
    path: Path, *, required_mode: Optional[int] = None, maximum: Optional[int] = None
) -> bytes:
    """Read a non-symlink regular file from one descriptor (portable Linux)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        metadata = os.fstat(fd)
        if not stat.S_ISREG(metadata.st_mode):
            raise OSError("unsafe non-regular path")
        if (
            required_mode is not None
            and stat.S_IMODE(metadata.st_mode) != required_mode
        ):
            raise OSError("insecure file permissions")
        if maximum is not None and (metadata.st_size < 0 or metadata.st_size > maximum):
            raise OSError("file exceeds size limit")
        chunks = []
        remaining = metadata.st_size
        while remaining:
            chunk = os.read(fd, min(remaining, 64 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) != metadata.st_size:
            raise OSError("file changed during read")
        return data
    finally:
        os.close(fd)


def _bounded(value: Any, maximum: int, label: str) -> None:
    if len(canonical_json(value)) > maximum:
        raise ReplayValidationError(f"{label} exceeds replay size limit")


def _valid_id(value: Any, label: str = "identifier") -> str:
    if not isinstance(value, str) or ID_PATTERN.fullmatch(value) is None:
        raise ReplayValidationError(f"Invalid {label}")
    return value


def _valid_name(value: Any, label: str = "name") -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or value != value.strip()
        or len(value) > 128
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ReplayValidationError(f"Invalid {label}")
    return value


PUBLIC_STATEMENT_TEXT_MAX_LENGTH = 1200


def is_valid_public_statement_text(
    value: Any, *, max_length: int = PUBLIC_STATEMENT_TEXT_MAX_LENGTH
) -> bool:
    """Return True when trimmed public statement text is producer/replay-safe.

    Accepted text must be non-empty after trim, at most ``max_length`` characters
    after trim, and contain no C0 controls (ord < 32) or DEL (127).
    """
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or len(text) > max_length:
        return False
    return not any(ord(char) < 32 or ord(char) == 127 for char in text)


def _reject_sensitive_keys(value: Any, *, overlays: bool = False) -> None:
    if isinstance(value, list):
        for item in value:
            _reject_sensitive_keys(item, overlays=overlays)
        return
    if not isinstance(value, Mapping):
        return
    for raw_key, item in value.items():
        if not isinstance(raw_key, str):
            raise ReplayValidationError("Replay JSON object keys must be strings")
        key = raw_key.casefold().replace("-", "_")
        if key in SENSITIVE_KEYS or any(
            marker in key
            for marker in ("directive", "authority", "capability", "action_context")
        ):
            raise ReplayValidationError("Sensitive category is forbidden")
        if overlays and key in PROTECTED_FIELDS:
            raise ReplayValidationError("Overlay cannot collide with replay envelope")
        if overlays and key in {
            "role",
            "role_visible",
            "shield",
            "shields",
            "seer_knowledge",
            "seer_knowledge_by_holder",
            "living_traitor_team",
        }:
            raise ReplayValidationError("Overlay cannot carry private knowledge")
        _reject_sensitive_keys(item, overlays=overlays)


def validate_overlays(
    overlays: Optional[Mapping[str, Any]], roster_ids: set[str]
) -> dict:
    if overlays is None:
        return {"contestant": {}, "traitor_team": {}, "audience": {}}
    if not isinstance(overlays, Mapping) or set(overlays) - OVERLAY_NAMES:
        raise ReplayValidationError("Unknown replay overlay")
    normalized = {"contestant": {}, "traitor_team": {}, "audience": {}}
    contestant = overlays.get("contestant", {})
    if not isinstance(contestant, Mapping):
        raise ReplayValidationError("Contestant overlay must map recipients")
    for recipient, content in contestant.items():
        _valid_id(recipient, "overlay recipient")
        if recipient not in roster_ids or not isinstance(content, Mapping):
            raise ReplayValidationError("Unknown or malformed overlay recipient")
        _reject_sensitive_keys(content, overlays=True)
        normalized["contestant"][recipient] = dict(content)
    for name in ("traitor_team", "audience"):
        content = overlays.get(name, {})
        if not isinstance(content, Mapping):
            raise ReplayValidationError("Replay overlay must be an object")
        _reject_sensitive_keys(content, overlays=True)
        normalized[name] = dict(content)
    _bounded(normalized, MAX_OVERLAY_BYTES, "Replay overlays")
    return normalized


def _validate_public_payload(
    value: Any,
    knowledge: Mapping[str, Any],
    event_type: str,
    envelope_day: int,
    envelope_phase: str,
) -> None:
    """Validate a closed top-level event schema and all known nested values."""
    roster_in_seat_order = list(knowledge["roster"])
    roster = {item["id"]: item for item in roster_in_seat_order}
    alive_ids = sorted(item["id"] for item in roster_in_seat_order if item["alive"])
    alive_names = [
        item["display_name"] for item in roster_in_seat_order if item["alive"]
    ]
    terminal_winner = (
        "traitor"
        if any(
            item["alive"] and item["role"] == "traitor" for item in roster_in_seat_order
        )
        else "faithful"
    )
    public_reveals = set(knowledge["public_role_reveal_ids"])
    allowed = EVENT_TOP_LEVEL.get(event_type)
    if allowed is None or set(value) - allowed:
        raise ReplayValidationError("Unknown public event field")
    _reject_sensitive_keys(value)

    def known_id(item: Any) -> None:
        if _valid_id(item, "public player ID") not in roster:
            raise ReplayValidationError("Unknown public player ID")

    def matching_name(player_id: Any, name: Any) -> None:
        known_id(player_id)
        if name != roster[player_id]["display_name"]:
            raise ReplayValidationError("Public player name does not match player ID")

    def bounded_int(item: Any, minimum: int = 0) -> None:
        if type(item) is not int or item < minimum or item > 1_000_000:
            raise ReplayValidationError("Invalid public numeric field")

    def ids(items: Any) -> None:
        if not isinstance(items, list) or len(items) > len(roster):
            raise ReplayValidationError("Malformed public player list")
        for item in items:
            known_id(item)

    def visit(item: Any, parent: str = "") -> None:
        if isinstance(item, list):
            if len(item) > 10_000:
                raise ReplayValidationError("Public list exceeds limit")
            for child in item:
                visit(child, parent)
            return
        if not isinstance(item, dict):
            return
        for key, child in item.items():
            if parent and key not in PUBLIC_NESTED_KEYS:
                raise ReplayValidationError("Unknown nested public event field")
            if key in {
                "player_id",
                "voter_id",
                "target_id",
                "selected_id",
                "speaker_id",
                "subject_id",
            }:
                known_id(child)
            elif key in {
                "eligible_voter_ids",
                "eligible_target_ids",
                "initial_tied_ids",
                "runoff_still_tied_ids",
                "highest_tied_ids",
                "candidate_order",
                "initial_roster_ids",
            }:
                ids(child)
            elif key in {
                "player_name",
                "voter_name",
                "target_name",
                "speaker_name",
                "subject_name",
            }:
                _valid_name(child, "public player name")
            elif key in {
                "day",
                "entry_day",
                "finale_round",
                "sequence_index",
                "index",
                "selected_index",
            }:
                bounded_int(
                    child, 1 if key != "selected_index" and key != "index" else 0
                )
            elif key in {"total_players", "num_traitors"}:
                bounded_int(child, 1)
            elif (
                key
                in {
                    "revote_triggered",
                    "random_resolution",
                    "role_revealed",
                    "is_revote",
                }
                and type(child) is not bool
            ):
                raise ReplayValidationError("Invalid public boolean field")
            elif key in {
                "explanation",
                "reason",
                "canonical_input",
                "text",
            }:
                if (
                    not isinstance(child, str)
                    or not child.strip()
                    or len(child) > 16_384
                ):
                    raise ReplayValidationError("Invalid bounded public content")
            elif key in {
                "stable_round_id",
                "round_id",
                "round_type",
                "resolution_type",
                "algorithm",
                "subround",
                "decision",
                "statement_id",
                "stage",
            } and (not isinstance(child, str) or not child or len(child) > 256):
                raise ReplayValidationError("Invalid bounded public label")
            elif key == "responds_to_statement_ids":
                if not isinstance(child, list) or len(child) > 256:
                    raise ReplayValidationError("Malformed response statement list")
                for statement_id in child:
                    if (
                        not isinstance(statement_id, str)
                        or not statement_id
                        or len(statement_id) > 128
                        or ID_PATTERN.fullmatch(statement_id) is None
                    ):
                        raise ReplayValidationError("Invalid response statement id")
                continue
            elif key == "digest" and (
                not isinstance(child, str) or HASH_PATTERN.fullmatch(child) is None
            ):
                raise ReplayValidationError("Invalid public digest")
            elif key in {"votes", "vote_counts", "tally"}:
                if not isinstance(child, dict):
                    raise ReplayValidationError("Malformed public vote map")
                for map_key, map_value in child.items():
                    known_id(map_key)
                    if key == "votes":
                        known_id(map_value)
                    else:
                        bounded_int(map_value)
                continue
            visit(child, key)

    visit(value)

    def bind_pairs(item: Any) -> None:
        """Bind all top-level and nested public ID/name pairs to the roster."""
        if isinstance(item, list):
            for child in item:
                bind_pairs(child)
        elif isinstance(item, dict):
            for id_key, name_key in (
                ("player_id", "player_name"),
                ("voter_id", "voter_name"),
                ("target_id", "target_name"),
                ("speaker_id", "speaker_name"),
                ("subject_id", "subject_name"),
            ):
                if id_key in item and name_key in item:
                    matching_name(item[id_key], item[name_key])
            for child in item.values():
                bind_pairs(child)

    bind_pairs(value)
    if event_type == "session_started" and value:
        if set(value) != allowed or not isinstance(value["players"], list):
            raise ReplayValidationError("Malformed session configuration")
        if len(value["players"]) != len(roster):
            raise ReplayValidationError("Session roster mismatch")
        expected_players = [
            {"id": player["id"], "name": player["display_name"]}
            for player in roster_in_seat_order
        ]
        for player in value["players"]:
            if not isinstance(player, dict) or set(player) != {"id", "name"}:
                raise ReplayValidationError("Malformed session roster")
            matching_name(player["id"], player["name"])
        if (
            value["players"] != expected_players
            or value["total_players"] != len(roster)
            or value["num_traitors"]
            != sum(player["role"] == "traitor" for player in roster_in_seat_order)
        ):
            raise ReplayValidationError("Malformed session configuration")
        if (
            not isinstance(value["rule_set"], str)
            or not value["rule_set"]
            or len(value["rule_set"]) > 128
        ):
            raise ReplayValidationError("Malformed rule set")
    elif (
        event_type == "day_started"
        and value
        and (
            set(value) != {"day"}
            or type(value["day"]) is not int
            or value["day"] < 1
            or value["day"] != envelope_day
        )
    ):
        raise ReplayValidationError("Malformed day event")
    elif (
        event_type == "phase_changed"
        and value
        and (
            set(value) != {"phase"}
            or value["phase"] not in PHASES
            or value["phase"] != envelope_phase
        )
    ):
        raise ReplayValidationError("Malformed phase event")
    elif event_type == "player_banished":
        required = {"player_id", "player_name", "role_revealed"}
        if not required <= set(value):
            raise ReplayValidationError("Malformed banishment")
        player_id = value["player_id"]
        matching_name(player_id, value["player_name"])
        if roster[player_id]["alive"]:
            raise ReplayValidationError("Banished player must be dead in snapshot")
        if value["role_revealed"] is True:
            if (
                value.get("role") != roster[player_id]["role"]
                or player_id not in public_reveals
            ):
                raise ReplayValidationError("Unauthorized public role reveal")
        elif "role" in value:
            raise ReplayValidationError("Hidden banishment role is forbidden")
    elif event_type == "finalist_banished":
        if (
            set(value) != {"player_id", "player_name", "role_revealed"}
            or value["role_revealed"] is not False
        ):
            raise ReplayValidationError("Final-firepit role must remain hidden")
        matching_name(value["player_id"], value["player_name"])
        if roster[value["player_id"]]["alive"]:
            raise ReplayValidationError("Finalist must be dead in snapshot")
    elif event_type == "player_murdered":
        if set(value) != {"player_id", "player_name"}:
            raise ReplayValidationError("Malformed murder event")
        matching_name(value["player_id"], value["player_name"])
        if roster[value["player_id"]]["alive"]:
            raise ReplayValidationError("Murdered player must be dead in snapshot")
    elif event_type == "game_ended":
        pot = value.get("prize_pot")
        if (
            value.get("winner") not in ROLES
            or not isinstance(value.get("survivors"), list)
            or isinstance(pot, bool)
            or not isinstance(pot, (int, float))
            or not math.isfinite(pot)
            or pot < 0
        ):
            raise ReplayValidationError("Malformed game end")
        for name in value["survivors"]:
            _valid_name(name, "survivor name")
        if value["survivors"] != alive_names or value["winner"] != terminal_winner:
            raise ReplayValidationError("Game end contradicts authoritative snapshot")
    elif event_type == "finale_ended" and (
        value.get("winner") != terminal_winner
        or value.get("terminal_condition")
        not in {"unanimous_end", "minimum_roster_reached"}
    ):
        raise ReplayValidationError("Malformed finale end")
    elif event_type == "finale_unresolved" and (
        value.get("winner") is not None
        or value.get("reason") != "max_days_without_valid_end"
    ):
        raise ReplayValidationError("Malformed unresolved finale")
    elif event_type == "finale_decision_round_published":
        record = value.get("decision_round")
        expected = {
            "day",
            "finale_round",
            "stable_round_id",
            "eligible_voter_ids",
            "allowed_options",
            "decisions",
        }
        if (
            not isinstance(record, dict)
            or set(record) != expected
            or record["allowed_options"] != ["end", "banish"]
            or not isinstance(record["decisions"], list)
        ):
            raise ReplayValidationError("Malformed finale decision round")
        if (
            record["day"] != envelope_day
            or record["eligible_voter_ids"] != alive_ids
            or len(record["decisions"]) != len(alive_ids)
            or [item.get("voter_id") for item in record["decisions"]] != alive_ids
        ):
            raise ReplayValidationError("Finale decision roster mismatch")
        for decision in record["decisions"]:
            if (
                not isinstance(decision, dict)
                or set(decision)
                != {"voter_id", "voter_name", "decision", "explanation"}
                or decision["decision"] not in {"end", "banish"}
            ):
                raise ReplayValidationError("Malformed finale decision")
            matching_name(decision["voter_id"], decision["voter_name"])
    elif event_type == "finale_started":
        if (
            set(value) != {"entry_day", "initial_roster_ids"}
            or value["entry_day"] != envelope_day
            or value["initial_roster_ids"] != alive_ids
        ):
            raise ReplayValidationError("Finale starting roster mismatch")
    elif event_type == "finale_ballot_round_published":
        record = value.get("ballot_round")
        required = {
            "day",
            "finale_round",
            "subround",
            "stable_round_id",
            "eligible_voter_ids",
            "eligible_target_ids",
            "ballots",
            "tally",
            "highest_tied_ids",
            "draw",
        }
        if not isinstance(record, dict) or set(record) != required:
            raise ReplayValidationError("Malformed finale ballot round")
        voters = record["eligible_voter_ids"]
        targets = record["eligible_target_ids"]
        ballots = record["ballots"]
        subround = record["subround"]
        if (
            record["day"] != envelope_day
            or subround not in {"initial", "runoff"}
            or voters != sorted(set(voters))
            or targets != sorted(set(targets))
            or not set(voters + targets) <= set(alive_ids)
            or (subround == "initial" and (voters != alive_ids or targets != alive_ids))
            or (
                subround == "runoff"
                and (not targets or voters != sorted(set(alive_ids) - set(targets)))
            )
            or not isinstance(ballots, list)
            or [item.get("voter_id") for item in ballots] != voters
        ):
            raise ReplayValidationError("Finale ballot roster mismatch")
        counts: dict[str, int] = {}
        ballot_keys = {
            "sequence_index",
            "voter_id",
            "voter_name",
            "target_id",
            "target_name",
            "explanation",
        }
        for index, ballot in enumerate(ballots, 1):
            if (
                not isinstance(ballot, dict)
                or set(ballot) != ballot_keys
                or ballot["sequence_index"] != index
                or ballot["target_id"] not in targets
                or ballot["target_id"] == ballot["voter_id"]
            ):
                raise ReplayValidationError("Malformed finale ballot")
            matching_name(ballot["voter_id"], ballot["voter_name"])
            matching_name(ballot["target_id"], ballot["target_name"])
            counts[ballot["target_id"]] = counts.get(ballot["target_id"], 0) + 1
        highest = max(counts.values()) if counts else 0
        leaders = sorted(key for key, count in counts.items() if count == highest)
        if (
            record["tally"] != {key: counts[key] for key in sorted(counts)}
            or record["highest_tied_ids"] != leaders
        ):
            raise ReplayValidationError("Finale ballot tally mismatch")
    elif event_type in {
        "ballot_round_published",
    } and not isinstance(value.get("ballot_round"), dict):
        raise ReplayValidationError("Malformed ballot publication")
    elif event_type == "vote_completed":
        required = {
            "votes",
            "vote_counts",
            "revote_triggered",
            "random_resolution",
            "resolution",
            "ballot_rounds",
            "public_vote_explanations",
        }
        if (
            set(value) != required
            or not isinstance(value["resolution"], dict)
            or not isinstance(value["ballot_rounds"], list)
            or not isinstance(value["public_vote_explanations"], list)
        ):
            raise ReplayValidationError("Malformed vote completion")
    elif event_type == "mission_completed":
        if set(value) != EVENT_TOP_LEVEL["mission_completed"]:
            raise ReplayValidationError("Malformed mission completion")
        _valid_name(value["mission_name"], "mission name")
        if not isinstance(value["succeeded"], bool):
            raise ReplayValidationError("Malformed mission completion")
        for key in ("earnings", "prize_pot"):
            amount = value[key]
            if (
                isinstance(amount, bool)
                or not isinstance(amount, (int, float))
                or not math.isfinite(amount)
                or amount < 0
            ):
                raise ReplayValidationError("Malformed mission amount")
        for key in ("participant_ids", "public_shield_holder_ids"):
            ids = value[key]
            if not isinstance(ids, list) or len(ids) != len(set(map(str, ids))):
                raise ReplayValidationError("Malformed mission player list")
            for player_id in ids:
                known_id(player_id)
        if not set(value["public_shield_holder_ids"]) <= set(value["participant_ids"]):
            raise ReplayValidationError("Shield holder outside mission participants")
    elif event_type == "roundtable_statement":
        required = {
            "statement_id",
            "stage",
            "speaker_id",
            "speaker_name",
            "subject_id",
            "subject_name",
            "text",
            "responds_to_statement_ids",
        }
        if set(value) != required:
            raise ReplayValidationError("Malformed roundtable statement")
        if value["stage"] not in {"accusation", "defence"}:
            raise ReplayValidationError("Invalid roundtable statement stage")
        if ID_PATTERN.fullmatch(value["statement_id"]) is None:
            raise ReplayValidationError("Invalid roundtable statement id")
        text = value["text"]
        if (
            not isinstance(text, str)
            or text != text.strip()
            or not is_valid_public_statement_text(
                text, max_length=PUBLIC_STATEMENT_TEXT_MAX_LENGTH
            )
        ):
            raise ReplayValidationError("Invalid roundtable statement text")
        matching_name(value["speaker_id"], value["speaker_name"])
        matching_name(value["subject_id"], value["subject_name"])
        response_ids = value["responds_to_statement_ids"]
        if not isinstance(response_ids, list) or len(response_ids) > 256:
            raise ReplayValidationError("Malformed response statement list")
        if value["stage"] == "accusation":
            if value["subject_id"] == value["speaker_id"] or response_ids:
                raise ReplayValidationError("Malformed accusation statement")
        elif value["subject_id"] != value["speaker_id"] or not response_ids:
            raise ReplayValidationError("Malformed defence statement")
        seen: set[str] = set()
        for statement_id in response_ids:
            if (
                not isinstance(statement_id, str)
                or ID_PATTERN.fullmatch(statement_id) is None
                or statement_id in seen
            ):
                raise ReplayValidationError("Invalid response statement id")
            seen.add(statement_id)


def capture_knowledge_snapshot(game_state: Any) -> dict:
    """Capture only immutable, allowlisted authoritative knowledge at emission."""
    roster = []
    ids: set[str] = set()
    for player in getattr(game_state, "players", []):
        player_id = _valid_id(getattr(player, "id", None), "player ID")
        if player_id in ids:
            raise ReplayValidationError("Duplicate player ID")
        ids.add(player_id)
        name = getattr(player, "name", None)
        role = getattr(getattr(player, "role", None), "value", None)
        _valid_name(name, "player name")
        if role not in {"faithful", "traitor"}:
            raise ReplayValidationError("Invalid true role")
        roster.append(
            {
                "id": player_id,
                "display_name": name,
                "alive": bool(player.alive),
                "role": role,
            }
        )

    public_reveals = sorted(
        set(getattr(game_state, "publicly_revealed_role_ids", set()))
    )
    if not set(public_reveals) <= ids:
        raise ReplayValidationError("Public role reveal references unknown player")
    living_traitors = sorted(
        item["id"] for item in roster if item["alive"] and item["role"] == "traitor"
    )

    seer: dict[str, list[dict]] = {}
    raw_seer = getattr(game_state, "seer_private_knowledge", {})
    if not isinstance(raw_seer, Mapping):
        raise ReplayValidationError("Malformed Seer knowledge")
    for holder, reveals in raw_seer.items():
        if holder not in ids or not isinstance(reveals, list):
            raise ReplayValidationError("Malformed Seer holder knowledge")
        clean = []
        seen_targets: set[str] = set()
        for reveal in reveals:
            if not isinstance(reveal, Mapping):
                raise ReplayValidationError("Malformed Seer reveal")
            if set(reveal) not in (
                {"target_player_id", "role"},
                {"directive_id", "target_player_id", "role"},
            ):
                raise ReplayValidationError("Malformed Seer reveal")
            target_id = reveal.get("target_player_id")
            role = reveal.get("role")
            if target_id not in ids or role not in ROLES or target_id in seen_targets:
                raise ReplayValidationError("Malformed Seer reveal")
            seen_targets.add(target_id)
            item = {"target_id": target_id, "role": role}
            directive_id = reveal.get("directive_id")
            if directive_id is not None:
                _valid_id(directive_id, "Seer directive ID")
                authorities = [
                    authority
                    for source in (
                        getattr(game_state, "seer_history", []),
                        getattr(game_state, "seer_directives", []),
                    )
                    for authority in source
                    if getattr(authority, "directive_id", None) == directive_id
                    and getattr(getattr(authority, "status", None), "value", None)
                    == "resolved"
                    and getattr(authority, "selected_target_id", None) == target_id
                    and getattr(authority, "private_reveal_result", None) == role
                ]
                days = {getattr(authority, "day", None) for authority in authorities}
                if len(days) == 1:
                    day = next(iter(days))
                    if type(day) is int and day >= 1:
                        item["day"] = day
            clean.append(item)
        seer[holder] = clean

    shields = []
    for grant in getattr(game_state, "shield_grants", []):
        item = {
            "grant_id": _valid_id(getattr(grant, "grant_id", None), "Shield grant ID"),
            "holder_id": getattr(grant, "holder_id", None),
            "awarded_day": getattr(grant, "awarded_day", None),
            "designated_murder_day": getattr(grant, "designated_murder_day", None),
            "visibility": getattr(getattr(grant, "visibility", None), "value", None),
            "status": getattr(getattr(grant, "status", None), "value", None),
        }
        if (
            item["holder_id"] not in ids
            or item["visibility"] not in {"public", "private"}
            or item["status"] not in {"pending", "consumed", "expired"}
            or type(item["awarded_day"]) is not int
            or type(item["designated_murder_day"]) is not int
            or item["awarded_day"] < 1
            or item["designated_murder_day"] < 1
        ):
            raise ReplayValidationError("Malformed Shield knowledge")
        shields.append(item)
    shields.sort(key=lambda item: item["grant_id"])

    snapshot = {
        "schema_version": KNOWLEDGE_SCHEMA_VERSION,
        "roster": roster,
        "public_role_reveal_ids": public_reveals,
        "living_traitor_team": living_traitors,
        "seer_knowledge_by_holder": seer,
        "shields": shields,
    }
    # UK S4 Secret Traitor: living Traitors hidden from the other Traitors and
    # the audience. Present only while one is active, so other games' snapshots
    # are unchanged.
    concealed = sorted(getattr(game_state, "concealed_traitor_ids", []) or [])
    if concealed:
        if not set(concealed) <= set(living_traitors):
            raise ReplayValidationError("Concealed Traitor must be a living Traitor")
        snapshot["concealed_traitor_ids"] = concealed
    # IE S2 night-one recruit: a living Traitor who has not met the other
    # Traitors yet (only during her recruitment night's murder).
    unmet = sorted(getattr(game_state, "unmet_recruit_ids", []) or [])
    if unmet:
        if not set(unmet) <= set(living_traitors):
            raise ReplayValidationError("Unmet recruit must be a living Traitor")
        snapshot["unmet_recruit_ids"] = unmet
    _bounded(snapshot, MAX_PAYLOAD_BYTES, "Knowledge snapshot")
    return json.loads(canonical_json(snapshot))


def build_host_snapshot(game_state: Any, session_id: str) -> dict:
    _valid_id(session_id, "session ID")
    phase = str(
        getattr(
            getattr(game_state, "phase", None),
            "value",
            getattr(game_state, "phase", ""),
        )
    )
    snapshot = {
        "schema_version": HOST_SNAPSHOT_SCHEMA_VERSION,
        "session_id": session_id,
        "day": getattr(game_state, "day", None),
        "phase": phase,
        "prize_pot": getattr(game_state, "prize_pot", None),
        "knowledge": capture_knowledge_snapshot(game_state),
    }
    _bounded(snapshot, MAX_CANONICAL_BYTES, "Host snapshot")
    return snapshot


def validate_host_snapshot(value: Any, session_id: str) -> dict:
    try:
        if not isinstance(value, dict) or set(value) != {
            "schema_version",
            "session_id",
            "day",
            "phase",
            "prize_pot",
            "knowledge",
        }:
            raise ReplayIntegrityError("Malformed private host snapshot")
        if (
            value["schema_version"] != HOST_SNAPSHOT_SCHEMA_VERSION
            or value["session_id"] != session_id
        ):
            raise ReplayIntegrityError("Private host snapshot identity mismatch")
        if (
            type(value["day"]) is not int
            or value["day"] < 1
            or value["phase"] not in PHASES
            or isinstance(value["prize_pot"], bool)
            or not isinstance(value["prize_pot"], (int, float))
            or not math.isfinite(value["prize_pot"])
            or value["prize_pot"] < 0
        ):
            raise ReplayIntegrityError("Malformed private host snapshot")
        canonical_json(value)
        validate_knowledge(value["knowledge"])
        return value
    except ReplayIntegrityError:
        raise
    except Exception as exc:
        raise ReplayIntegrityError("Malformed private host snapshot") from exc


def validate_knowledge(value: Any) -> dict:
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != KNOWLEDGE_SCHEMA_VERSION
    ):
        raise ReplayIntegrityError("Malformed replay knowledge snapshot")
    required = {
        "schema_version",
        "roster",
        "public_role_reveal_ids",
        "living_traitor_team",
        "seer_knowledge_by_holder",
        "shields",
    }
    optional = {"concealed_traitor_ids", "unmet_recruit_ids"}
    if not (required <= set(value) <= required | optional) or not isinstance(
        value["roster"], list
    ):
        raise ReplayIntegrityError("Malformed replay knowledge snapshot")
    ids = set()
    for player in value["roster"]:
        if not isinstance(player, dict) or set(player) != {
            "id",
            "display_name",
            "alive",
            "role",
        }:
            raise ReplayIntegrityError("Malformed replay roster")
        _valid_id(player["id"], "player ID")
        if (
            player["id"] in ids
            or player["role"] not in {"faithful", "traitor"}
            or type(player["alive"]) is not bool
        ):
            raise ReplayIntegrityError("Malformed replay roster")
        _valid_name(player["display_name"], "display name")
        ids.add(player["id"])
    reveals = value["public_role_reveal_ids"]
    team = value["living_traitor_team"]
    if (
        not isinstance(reveals, list)
        or len(reveals) != len(set(reveals))
        or reveals != sorted(reveals)
        or not set(reveals) <= ids
        or not isinstance(team, list)
        or team != sorted(team)
        or team
        != sorted(
            item["id"]
            for item in value["roster"]
            if item["alive"] and item["role"] == "traitor"
        )
    ):
        raise ReplayIntegrityError("Malformed replay role knowledge")
    if "concealed_traitor_ids" in value:
        concealed = value["concealed_traitor_ids"]
        if (
            not isinstance(concealed, list)
            or not concealed
            or concealed != sorted(set(concealed))
            or not set(concealed) <= set(team)
            or len(concealed) >= len(team)
        ):
            raise ReplayIntegrityError("Malformed replay role knowledge")
    if "unmet_recruit_ids" in value:
        unmet = value["unmet_recruit_ids"]
        if (
            not isinstance(unmet, list)
            or not unmet
            or unmet != sorted(set(unmet))
            or not set(unmet) <= set(team)
        ):
            raise ReplayIntegrityError("Malformed replay role knowledge")
    seer = value["seer_knowledge_by_holder"]
    if not isinstance(seer, dict) or set(seer) - ids:
        raise ReplayIntegrityError("Malformed replay private knowledge")
    for holder_reveals in seer.values():
        if not isinstance(holder_reveals, list):
            raise ReplayIntegrityError("Malformed replay Seer knowledge")
        seen_targets: set[str] = set()
        for reveal in holder_reveals:
            if (
                not isinstance(reveal, dict)
                or set(reveal)
                not in ({"target_id", "role"}, {"target_id", "role", "day"})
                or reveal.get("target_id") not in ids
                or reveal.get("target_id") in seen_targets
                or reveal.get("role") not in {"faithful", "traitor"}
                or (
                    "day" in reveal
                    and (type(reveal["day"]) is not int or reveal["day"] < 1)
                )
            ):
                raise ReplayIntegrityError("Malformed replay Seer knowledge")
            seen_targets.add(reveal["target_id"])
    shields = value["shields"]
    if not isinstance(shields, list) or shields != sorted(
        shields,
        key=lambda item: item.get("grant_id", "") if isinstance(item, dict) else "",
    ):
        raise ReplayIntegrityError("Malformed replay Shield knowledge")
    grant_ids = set()
    for shield in shields:
        if (
            not isinstance(shield, dict)
            or set(shield)
            != {
                "grant_id",
                "holder_id",
                "awarded_day",
                "designated_murder_day",
                "visibility",
                "status",
            }
            or shield.get("grant_id") in grant_ids
            or shield.get("holder_id") not in ids
            or shield.get("visibility") not in {"public", "private"}
            or shield.get("status") not in {"pending", "consumed", "expired"}
            or type(shield.get("awarded_day")) is not int
            or type(shield.get("designated_murder_day")) is not int
            or shield.get("awarded_day") < 1
            or shield.get("designated_murder_day") < 1
        ):
            raise ReplayIntegrityError("Malformed replay Shield knowledge")
        _valid_id(shield["grant_id"], "Shield grant ID")
        grant_ids.add(shield["grant_id"])
    canonical_json(value)
    return value


def make_record(
    *,
    session_id: str,
    sequence: int,
    day: int,
    phase: str,
    ordinal: int,
    event_type: str,
    public_payload: Mapping[str, Any],
    overlays: Optional[Mapping[str, Any]],
    knowledge: Mapping[str, Any],
    previous_hash: str,
) -> dict:
    _valid_id(session_id, "session ID")
    if (
        type(sequence) is not int
        or sequence < 1
        or type(day) is not int
        or day < 1
        or type(ordinal) is not int
        or ordinal < 1
    ):
        raise ReplayValidationError("Invalid replay order")
    if (
        not isinstance(phase, str)
        or not phase
        or not isinstance(event_type, str)
        or not event_type
    ):
        raise ReplayValidationError("Invalid replay logical identity")
    if phase not in PHASES:
        raise ReplayValidationError("Unknown replay phase")
    try:
        EventType(event_type)
    except (TypeError, ValueError) as exc:
        raise ReplayValidationError("Unknown replay event type") from exc
    if not isinstance(public_payload, Mapping):
        raise ReplayValidationError("Public payload must be an object")
    payload = dict(public_payload)
    _bounded(payload, MAX_PAYLOAD_BYTES, "Public payload")
    validated_knowledge = validate_knowledge(dict(knowledge))
    _validate_public_payload(payload, validated_knowledge, event_type, day, phase)
    roster_ids = {item["id"] for item in validated_knowledge["roster"]}
    clean_overlays = validate_overlays(overlays, roster_ids)
    overlay_contents = [
        *clean_overlays["contestant"].values(),
        clean_overlays["traitor_team"],
        clean_overlays["audience"],
    ]
    if any(set(content) & set(payload) for content in overlay_contents):
        raise ReplayValidationError("Overlay cannot collide with public payload")
    if HASH_PATTERN.fullmatch(previous_hash) is None:
        raise ReplayValidationError("Invalid previous replay hash")
    semantic = {
        "schema_version": REPLAY_SCHEMA_VERSION,
        "session_id": session_id,
        "event_id": hashlib.sha256(f"{session_id}:{sequence}".encode()).hexdigest(),
        "sequence": sequence,
        "day": day,
        "phase": phase,
        "ordinal": ordinal,
        "type": event_type,
        "public_payload": payload,
        "overlays": clean_overlays,
        "knowledge": validated_knowledge,
        "previous_hash": previous_hash,
    }
    digest = hashlib.sha256(canonical_json(semantic)).hexdigest()
    record = {**semantic, "hash": digest}
    _bounded(record, MAX_CANONICAL_BYTES, "Canonical replay record")
    return record


def validate_chain(records: Sequence[Any], session_id: str) -> list[dict]:
    if len(records) > MAX_EVENTS:
        raise ReplayIntegrityError("Replay event count exceeds limit")
    previous = GENESIS_HASH
    clean = []
    ordinals: dict[tuple[int, str], int] = {}
    for expected, record in enumerate(records, 1):
        try:
            if not isinstance(record, dict) or record.get("session_id") != session_id:
                raise ReplayIntegrityError("Canonical replay identity mismatch")
            if (
                record.get("sequence") != expected
                or record.get("previous_hash") != previous
            ):
                raise ReplayIntegrityError("Canonical replay order mismatch")
            key = (record.get("day"), record.get("phase"))
            ordinal = ordinals.get(key, 0) + 1
            if record.get("ordinal") != ordinal:
                raise ReplayIntegrityError("Canonical replay ordinal mismatch")
            rebuilt = make_record(
                session_id=session_id,
                sequence=expected,
                day=record.get("day"),
                phase=record.get("phase"),
                ordinal=ordinal,
                event_type=record.get("type"),
                public_payload=record.get("public_payload"),
                overlays=record.get("overlays"),
                knowledge=record.get("knowledge"),
                previous_hash=previous,
            )
            if record != rebuilt:
                raise ReplayIntegrityError("Canonical replay hash or schema mismatch")
            ordinals[key] = ordinal
            previous = record["hash"]
            clean.append(record)
        except ReplayIntegrityError:
            raise
        except Exception as exc:
            raise ReplayIntegrityError("Malformed canonical replay record") from exc
    return clean


def load_canonical(path: Path, session_id: str) -> list[dict]:
    if not path.exists():
        return []
    try:
        raw = read_regular_file(
            path, required_mode=0o600, maximum=MAX_EVENTS * MAX_CANONICAL_BYTES
        )
        if (
            not raw
            or not raw.endswith(b"\n")
            or len(raw) > MAX_EVENTS * MAX_CANONICAL_BYTES
        ):
            raise ReplayIntegrityError(
                "Canonical replay is empty, truncated, or oversized"
            )
        records = []
        for line in raw.splitlines():
            if not line or len(line) > MAX_CANONICAL_BYTES:
                raise ReplayIntegrityError("Malformed canonical replay line")
            records.append(json.loads(line))
        return validate_chain(records, session_id)
    except ReplayIntegrityError:
        raise
    except Exception as exc:
        raise ReplayIntegrityError("Unable to validate canonical replay") from exc


def _project_knowledge(
    snapshot: Mapping[str, Any], mode: str, viewer_id: Optional[str]
) -> dict:
    validate_knowledge(dict(snapshot))
    roster_ids = {item["id"] for item in snapshot["roster"]}
    if mode not in MODES:
        raise ReplayValidationError("Unknown projection mode")
    if mode != "public":
        if viewer_id is None:
            raise ReplayValidationError("Private projection requires viewer ID")
        _valid_id(viewer_id, "viewer ID")
        if viewer_id not in roster_ids:
            raise ReplayValidationError("Unknown projection viewer")
    if mode == "traitor_team" and viewer_id not in snapshot["living_traitor_team"]:
        raise ReplayValidationError("Viewer is not an authoritative living Traitor")

    reveal_ids = set(snapshot["public_role_reveal_ids"])
    # The active Secret Traitor knows the whole team; nobody else (regular
    # Traitors, Faithfuls, public, audience) learns her until her power ends.
    concealed = set(snapshot.get("concealed_traitor_ids", []))
    team = list(snapshot["living_traitor_team"])
    visible_team = team if viewer_id in concealed else [pid for pid in team if pid not in concealed]
    # An IE night-one recruit sees only herself until her first night ends.
    if viewer_id in set(snapshot.get("unmet_recruit_ids", [])):
        visible_team = [viewer_id]
    roster = []
    for item in snapshot["roster"]:
        role = None
        # While a Traitor is concealed the audience sees the known Traitors and
        # the dead, but no living Faithful's role: otherwise she would be the
        # only living player without one.
        audience_sees = item["id"] not in concealed and (
            not concealed or not item["alive"] or item["role"] == "traitor"
        )
        if (
            item["id"] in reveal_ids
            or (mode == "audience" and audience_sees)
            or (mode == "contestant" and item["id"] == viewer_id)
        ):
            role = item["role"]
        if (
            mode in {"contestant", "traitor_team"}
            and viewer_id in team
            and item["id"] in visible_team
        ):
            role = item["role"]
        roster.append(
            {
                "id": item["id"],
                "display_name": item["display_name"],
                "alive": item["alive"],
                "role_visible": role,
            }
        )

    shields = []
    for grant in snapshot["shields"]:
        visible = grant["visibility"] == "public" or mode == "audience"
        if mode in {"contestant", "traitor_team"} and grant["holder_id"] == viewer_id:
            visible = True
        if visible:
            shields.append(copy.deepcopy(grant))
    result = {"roster": roster, "shields": shields}
    if mode == "contestant":
        reveals = snapshot["seer_knowledge_by_holder"].get(viewer_id, [])
        if reveals:
            result["seer_knowledge"] = copy.deepcopy(reveals)
        if viewer_id in team:
            result["living_traitor_team"] = list(visible_team)
    elif mode == "traitor_team":
        result["living_traitor_team"] = list(visible_team)
        reveals = snapshot["seer_knowledge_by_holder"].get(viewer_id, [])
        if reveals:
            result["seer_knowledge"] = copy.deepcopy(reveals)
    elif mode == "audience":
        result["living_traitor_team"] = [pid for pid in team if pid not in concealed]
        result["seer_knowledge_by_holder"] = copy.deepcopy(
            snapshot["seer_knowledge_by_holder"]
        )
    return result


def project_knowledge(
    snapshot: Mapping[str, Any],
    *,
    mode: str = "public",
    viewer_id: Optional[str] = None,
) -> dict:
    """Public entry point for the shared replay/live historical POV matrix."""
    return _project_knowledge(snapshot, mode, viewer_id)


def project_replay(
    records: Sequence[Mapping[str, Any]],
    *,
    mode: str = "public",
    viewer_id: Optional[str] = None,
) -> list[dict]:
    if mode not in MODES:
        raise ReplayValidationError("Unknown projection mode")
    projected = []
    for record in records:
        knowledge = _project_knowledge(record["knowledge"], mode, viewer_id)
        payload = copy.deepcopy(record["public_payload"])
        overlay = {}
        if mode == "contestant":
            overlay = record["overlays"]["contestant"].get(viewer_id, {})
        elif mode == "traitor_team":
            overlay = record["overlays"]["traitor_team"]
        elif mode == "audience":
            overlay = record["overlays"]["audience"]
        if set(overlay) & PROTECTED_FIELDS:
            raise ReplayIntegrityError(
                "Persisted overlay collides with replay envelope"
            )
        payload.update(copy.deepcopy(overlay))
        projected.append(
            {
                "schema_version": REPLAY_SCHEMA_VERSION,
                "session_id": record["session_id"],
                "event_id": record["event_id"],
                "sequence": record["sequence"],
                "day": record["day"],
                "phase": record["phase"],
                "ordinal": record["ordinal"],
                "type": record["type"],
                "previous_hash": record["previous_hash"],
                "hash": record["hash"],
                "payload": payload,
                "knowledge": knowledge,
            }
        )
    return projected

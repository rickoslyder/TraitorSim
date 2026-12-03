"""Host-only audit export of director-boundary decisions.

``data/sessions/<id>/host_audit.json`` (mode 0600, atomic) holds every
host-only decision record a run needs for an audit: director policy
evaluations, recruitment directives and outcomes, the pardon record, Seer
directives and results, the Secret Traitor record and the night murder
decisions. It also carries the true-role roster, so it is never part of any
public artifact: ``events.jsonl``, ``world_snapshot.json``, the canonical
replay public payloads and every projection are built without it, and no API
route reads it.
"""

from __future__ import annotations

import json
from enum import Enum
from typing import Any, Dict, Mapping, Optional

HOST_AUDIT_FILENAME = "host_audit.json"
HOST_AUDIT_SCHEMA_VERSION = 1


def _to_jsonable(value: Any) -> Any:
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return _to_jsonable(value.to_dict())
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_to_jsonable(v) for v in value]
        return sorted(items, key=str) if isinstance(value, (set, frozenset)) else items
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def build_host_audit(
    game_state: Any,
    session_id: str,
    ruleset_identity: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Collect the host-only decision records from authoritative state."""
    phase = getattr(game_state, "phase", None)
    get = lambda name, default=None: getattr(game_state, name, default)  # noqa: E731
    audit = {
        "schema_version": HOST_AUDIT_SCHEMA_VERSION,
        "visibility": "host_only",
        "session_id": session_id,
        "ruleset": dict(ruleset_identity) if ruleset_identity else None,
        "day": get("day"),
        "phase": getattr(phase, "value", phase),
        "lifecycle_result": get("lifecycle_result"),
        "roster": [
            {
                "id": p.id,
                "name": p.name,
                "role": getattr(p.role, "value", p.role),
                "alive": bool(p.alive),
                "was_recruited": bool(getattr(p, "was_recruited", False)),
            }
            for p in (get("players") or [])
        ],
        "director_policy_history": get("director_policy_history", []),
        "director_recruitment_policy_history": get(
            "director_recruitment_policy_history", []
        ),
        "last_traitor_banishment_day": get("last_traitor_banishment_day"),
        "recruitment_directives": get("recruitment_directives", []),
        "recruitment_history": get("recruitment_history", []),
        "recruited_players": get("recruited_players", []),
        "unmet_recruit_ids": get("unmet_recruit_ids", []),
        "pardon_record": get("pardon_record"),
        "seer_directives": get("seer_directives", []),
        "seer_history": get("seer_history", []),
        "seer_private_knowledge": get("seer_private_knowledge", {}),
        "secret_traitor_record": get("secret_traitor_record"),
        "secret_traitor_power_end_day": get("secret_traitor_power_end_day"),
        "murder_decision_history": get("murder_decision_history", []),
        "prize_adjustment_history": get("prize_adjustment_history", []),
        "no_murder_final_transition": get("no_murder_final_transition"),
        "prize_award": get("prize_award"),
        "shield_grants": get("shield_grants", []),
        "shield_knowers": get("shield_knowers", {}),
        "shield_disclosure_history": get("shield_disclosure_history", []),
        "public_day_record": get("public_day_record", []),
    }
    return _to_jsonable(audit)


def encode_host_audit(audit: Mapping[str, Any]) -> bytes:
    return (json.dumps(audit, indent=2, sort_keys=True) + "\n").encode("utf-8")

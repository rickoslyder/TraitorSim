"""Non-fatal real-brand leak validation for narrative and persona text.

Wraps ``utils.world_flavor.detect_forbidden_brands``. A finding is logged as a
warning and returned; it never raises, blocks, or rewrites the text. The
simulation stays in-universe by guidance (overlay brand examples, the GM
system instruction), and this validator reports where that guidance slipped.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, List, Mapping, Optional, Tuple

from ..utils.world_flavor import detect_forbidden_brands

logger = logging.getLogger("traitorsim.world.brand_leaks")

PERSONA_TEXT_FIELDS = (
    "name",
    "backstory",
    "strategic_approach",
    "formative_challenge",
    "political_beliefs",
    "hobbies",
    "key_relationships",
)


@dataclass(frozen=True)
class BrandLeakFinding:
    source: str
    brands: Tuple[str, ...]


def check_text(
    text: Any, source: str, *, log: Optional[logging.Logger] = None
) -> Optional[BrandLeakFinding]:
    """Log and return a finding when ``text`` names a forbidden real brand."""
    try:
        if not isinstance(text, str) or not text:
            return None
        brands = tuple(detect_forbidden_brands(text))
    except Exception as exc:  # pragma: no cover - validator must never break a game
        (log or logger).warning("brand-leak validator failed on %s: %s", source, exc)
        return None
    if not brands:
        return None
    (log or logger).warning(
        "brand-leak: %s names real-world brand(s) %s", source, ", ".join(brands)
    )
    return BrandLeakFinding(source, brands)


def _flatten(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        return " ".join(_flatten(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_flatten(v) for v in value)
    return ""


def check_personas(
    personas: Iterable[Mapping[str, Any]], *, log: Optional[logging.Logger] = None
) -> List[BrandLeakFinding]:
    """Check each persona card's free-text fields; one finding per persona."""
    findings = []
    for persona in personas:
        text = " ".join(_flatten(persona.get(field)) for field in PERSONA_TEXT_FIELDS)
        label = persona.get("skeleton_id") or persona.get("name") or "unknown"
        finding = check_text(text, f"persona {label}", log=log)
        if finding is not None:
            findings.append(finding)
    return findings

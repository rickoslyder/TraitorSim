"""Season-appropriate casting from the ruleset roster and the season overlay.

The overlay's ``casting`` block (layer (b)) says which cast edition the season
uses (``civilian`` or ``celebrity``, and it must equal the ruleset identity's
edition) and which origins fit its cultural setting. ``select_cast`` ranks the
persona library by that fit, keeps the existing archetype-diversity rule
(at most ``max_per_archetype`` per archetype, relaxed only when the library
runs short), never casts two contestants who share a first name or any
surname part (also relaxed only when the library runs short, after the
archetype cap), and returns exactly ``count`` cards.

The shipped library is mostly UK civilians. When a season's fit pool is
smaller than the roster (an Irish or American cast, a celebrity edition), the
remainder is filled from the rest of the library and the shortfall is logged
and reported; casting never fails a game for it.
"""

from __future__ import annotations

import logging
import random as _random
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..core.rulesets import ActiveRuleset

logger = logging.getLogger("traitorsim.world.casting")

CAST_EDITIONS = ("civilian", "celebrity")
CASTING_REQUIRED_KEYS = ("edition", "origin_terms")


class CastingError(ValueError):
    """The overlay casting block is malformed or contradicts the ruleset."""


def validate_casting(casting: object, active: ActiveRuleset) -> Mapping[str, Any]:
    rid = active.ruleset_id
    if not isinstance(casting, dict) or any(k not in casting for k in CASTING_REQUIRED_KEYS):
        raise CastingError(f"overlay {rid!r} casting is incomplete")
    if casting["edition"] not in CAST_EDITIONS:
        raise CastingError(f"overlay {rid!r} has unknown cast edition {casting['edition']!r}")
    if casting["edition"] != active.identity["edition"]:
        raise CastingError(
            f"overlay {rid!r} cast edition {casting['edition']!r} contradicts the "
            f"ruleset edition {active.identity['edition']!r}"
        )
    terms = casting["origin_terms"]
    if not isinstance(terms, list) or not terms or not all(isinstance(t, str) and t for t in terms):
        raise CastingError(f"overlay {rid!r} origin_terms must be non-empty strings")
    if casting["edition"] == "celebrity":
        occupations = casting.get("public_figure_occupations")
        if not isinstance(occupations, list) or not occupations:
            raise CastingError(f"overlay {rid!r} celebrity casting needs public_figure_occupations")
    return casting


def _neutral_casting(active: ActiveRuleset) -> Dict[str, Any]:
    return {"edition": active.identity["edition"], "origin_terms": [], "public_figure_occupations": []}


def casting_for(active: ActiveRuleset, overlay: Mapping[str, Any]) -> Mapping[str, Any]:
    casting = overlay.get("casting")
    return casting if casting else _neutral_casting(active)


def _matches(terms: Sequence[str], text: str) -> bool:
    # Case-sensitive: origin terms are proper nouns, and "US" must not match "us".
    return any(re.search(rf"\b{re.escape(t)}\b", text) for t in terms)


def persona_fit(persona: Mapping[str, Any], casting: Mapping[str, Any]) -> Tuple[bool, bool]:
    """``(origin_fits, edition_fits)`` for one persona card."""
    demographics = persona.get("demographics") or {}
    origin_text = f"{demographics.get('location') or ''} {persona.get('backstory') or ''}"
    origin = _matches(casting.get("origin_terms") or [], origin_text)
    if casting.get("edition") == "celebrity":
        occupation = str(demographics.get("occupation") or "").lower()
        edition = occupation in {o.lower() for o in casting.get("public_figure_occupations") or []}
    else:
        edition = True
    return origin, edition


@dataclass(frozen=True)
class CastingReport:
    ruleset_id: str
    edition: str
    roster_size: int
    requested: int
    edition_fit: int
    origin_fit: int
    full_fit: int

    @property
    def shortfall(self) -> int:
        return max(0, self.requested - self.full_fit)


# Honorifics and titles that are not a contestant's first name.
_NAME_TITLES = frozenset(
    {"dr", "rev", "reverend", "sir", "dame", "lady", "lord", "prof", "professor",
     "mr", "mrs", "ms", "miss", "mx", "captain", "capt"}
)


def name_keys(name: str) -> Tuple[str, frozenset]:
    """``(first_name, surname_parts)`` for duplicate-name checks.

    Nicknames in quotes and titles are ignored; a double-barrelled surname
    counts each part, so "Ashworth-Clarke" clashes with "Ashworth".
    """
    text = re.sub(r"[\"'\u2018\u2019\u201c\u201d][^\"'\u2018\u2019\u201c\u201d]*[\"'\u2018\u2019\u201c\u201d]", " ", str(name or ""))
    tokens = [t for t in text.split() if t.lower().strip(".") not in _NAME_TITLES]
    if not tokens:
        return "", frozenset()
    first = tokens[0].lower()
    surname = frozenset(
        part for part in tokens[-1].lower().split("-") if part
    ) if len(tokens) > 1 else frozenset()
    return first, surname


class _NameGuard:
    """Tracks first names and surname parts already cast in one game."""

    def __init__(self) -> None:
        self.firsts: set = set()
        self.surnames: set = set()

    def clashes(self, persona: Mapping[str, Any]) -> bool:
        first, surname = name_keys(persona.get("name", ""))
        return (bool(first) and first in self.firsts) or bool(surname & self.surnames)

    def add(self, persona: Mapping[str, Any]) -> None:
        first, surname = name_keys(persona.get("name", ""))
        if first:
            self.firsts.add(first)
        self.surnames.update(surname)


def _diverse_take(
    tiers: Sequence[List[Mapping[str, Any]]],
    count: int,
    max_per_archetype: int,
    *,
    unique_names: bool = True,
) -> List[Mapping[str, Any]]:
    counts: Dict[Any, int] = {}
    selected: List[Mapping[str, Any]] = []
    taken = set()
    names = _NameGuard()

    def take(persona: Mapping[str, Any]) -> None:
        selected.append(persona)
        taken.add(id(persona))
        names.add(persona)
        archetype = persona.get("archetype", "unknown")
        counts[archetype] = counts.get(archetype, 0) + 1

    # Passes run strictest first and relax only when the library cannot fill
    # the roster otherwise: unique names and the archetype cap; then unique
    # names alone (names matter more on screen than archetype balance); then
    # anything. Tiers are visited best-fit first in every pass.
    passes = [(True, True), (True, False), (False, False)] if unique_names else [
        (False, True), (False, False)
    ]
    for need_unique, need_cap in passes:
        for tier in tiers:
            for persona in tier:
                if len(selected) >= count:
                    return selected
                if id(persona) in taken:
                    continue
                if need_unique and names.clashes(persona):
                    continue
                if need_cap and counts.get(persona.get("archetype", "unknown"), 0) >= max_per_archetype:
                    continue
                take(persona)
    return selected


def select_cast(
    personas: Sequence[Mapping[str, Any]],
    active: ActiveRuleset,
    overlay: Mapping[str, Any],
    count: int,
    *,
    max_per_archetype: int = 2,
    rng: Any = None,
) -> Tuple[List[Mapping[str, Any]], CastingReport]:
    """Pick ``count`` persona cards that best fit this season's cast."""
    rng = rng or _random
    if count > len(personas):
        raise ValueError(
            f"Not enough personas in library: requested {count}, available {len(personas)}"
        )
    casting = casting_for(active, overlay)
    pool = list(personas)
    rng.shuffle(pool)
    tiers: List[List[Mapping[str, Any]]] = [[], [], [], []]
    edition_fit = origin_fit = 0
    for persona in pool:
        origin, edition = persona_fit(persona, casting)
        edition_fit += edition
        origin_fit += origin
        # Edition outranks origin: a celebrity season wants public figures first.
        tiers[(0 if edition else 2) + (0 if origin else 1)].append(persona)
    selected = _diverse_take(tiers, count, max_per_archetype)
    clashes = _name_clash_count(selected)
    if clashes:
        logger.warning(
            "casting: %s cast repeats %d first name(s)/surname(s); the library "
            "cannot fill %d places with unique names",
            active.ruleset_id,
            clashes,
            count,
        )
    rng.shuffle(selected)
    full = sum(1 for p in selected if all(persona_fit(p, casting)))
    report = CastingReport(
        ruleset_id=active.ruleset_id,
        edition=casting["edition"],
        roster_size=int(active.mechanics["roster"]["size"]),
        requested=count,
        edition_fit=edition_fit,
        origin_fit=origin_fit,
        full_fit=full,
    )
    if report.shortfall:
        logger.warning(
            "casting: %s %s cast has %d/%d season-fit personas (library has %d "
            "edition-fit, %d origin-fit); filled the rest from the wider library",
            active.ruleset_id,
            report.edition,
            full,
            count,
            edition_fit,
            origin_fit,
        )
    return selected, report


def _name_clash_count(selected: Sequence[Mapping[str, Any]]) -> int:
    guard = _NameGuard()
    clashes = 0
    for persona in selected:
        if guard.clashes(persona):
            clashes += 1
        guard.add(persona)
    return clashes


def cast_for_game(
    loader: Any,
    active: ActiveRuleset,
    overlay: Mapping[str, Any],
    count: int,
    *,
    log: Optional[logging.Logger] = None,
) -> List[Mapping[str, Any]]:
    """Engine entry point: season casting plus non-fatal brand-leak checks."""
    from .brand_leaks import check_personas

    personas, report = select_cast(loader.personas, active, overlay, count)
    (log or logger).info(
        "Cast %d personas for %s (%s edition, %d season-fit)",
        len(personas),
        report.ruleset_id,
        report.edition,
        report.full_fit,
    )
    # Module logger: findings must be visible even when the engine logger
    # does not propagate.
    check_personas(personas)
    return personas

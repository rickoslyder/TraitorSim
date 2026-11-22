"""Select a complete vote/banish/murder day and compile a visual replay plan."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ..events.schemas import EventType, GameEvent
from .models import ReplayPlan, ReplayScene


class NoCompleteDayError(ValueError):
    """No single day contains vote then banish then murder in log order."""


@dataclass(frozen=True)
class IndexedEvent:
    index: int
    event: GameEvent

    @property
    def provenance_id(self) -> str:
        return f"{self.event.session_id}:event:{self.index:06d}"


@dataclass(frozen=True)
class CompleteDayTrio:
    day: int
    vote: IndexedEvent
    banishment: IndexedEvent
    murder: IndexedEvent


def _trio_for_day(day_events: List[IndexedEvent]) -> Optional[CompleteDayTrio]:
    vote: Optional[IndexedEvent] = None
    banishment: Optional[IndexedEvent] = None
    murder: Optional[IndexedEvent] = None
    for indexed in day_events:
        etype = indexed.event.type
        if vote is None and etype == EventType.VOTE_COMPLETED:
            vote = indexed
        elif (
            vote is not None
            and banishment is None
            and etype == EventType.PLAYER_BANISHED
        ):
            banishment = indexed
        elif (
            vote is not None
            and banishment is not None
            and murder is None
            and etype == EventType.PLAYER_MURDERED
        ):
            murder = indexed
            break
    if vote is None or banishment is None or murder is None:
        return None
    return CompleteDayTrio(
        day=vote.event.day,
        vote=vote,
        banishment=banishment,
        murder=murder,
    )


def select_latest_complete_day(events: List[GameEvent]) -> CompleteDayTrio:
    """Return the highest day with vote then banish then murder, never mixing days."""
    by_day: dict[int, List[IndexedEvent]] = {}
    for index, event in enumerate(events):
        by_day.setdefault(event.day, []).append(IndexedEvent(index=index, event=event))

    selected: Optional[CompleteDayTrio] = None
    for day in sorted(by_day):
        trio = _trio_for_day(by_day[day])
        if trio is not None:
            selected = trio
    if selected is None:
        raise NoCompleteDayError("no complete day")
    return selected


PROJECT = "traitorsim"
MAX_COST_USD = 1.2
SCENE_DURATION = 5
SCENE_RESOLUTION = "768P"
SCENE_ASPECT = "16:9"
MAX_NAME_LEN = 40
ALLOWED_ROLES = {"faithful", "traitor"}

VISUAL_BIBLE = (
    "Setting: a fictional Scottish gothic castle. "
    "Style: cinematic reality-competition reconstruction. "
    "Wardrobe: the same anonymous wardrobe palette on every contestant. "
    "Constraints: no captions, logos, or on-screen text; "
    "no recognizable public figures; clearly non-graphic."
)

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_TAG = re.compile(r"<[^>]*>")
_NAME_KEEP = re.compile(r"[^\w\s\-']+", flags=re.UNICODE)

SCENE_SPECS = (
    ("round-table-vote", "Round Table Vote"),
    ("banishment-reveal", "Banishment Reveal"),
    ("turret-aftermath", "Turret Aftermath"),
)


def sanitize_display_name(raw: Any) -> Optional[str]:
    """Keep a short human-readable name; drop control chars, URLs, and markup."""
    if not isinstance(raw, str):
        return None
    text = _CONTROL.sub(" ", raw)
    text = _URL.sub(" ", text)
    text = _TAG.sub(" ", text)
    text = _NAME_KEEP.sub(" ", text)
    text = " ".join(text.split())
    if not text:
        return None
    return text[:MAX_NAME_LEN]


def scene_seed(replay_id: str, scene_id: str) -> int:
    digest = hashlib.sha256(f"{replay_id}:{scene_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big")


def _player_names(events: List[GameEvent], session_id: str) -> Dict[str, str]:
    names: Dict[str, str] = {}
    for event in events:
        if event.session_id != session_id or event.type != EventType.SESSION_STARTED:
            continue
        players = event.payload.get("players")
        if not isinstance(players, list):
            continue
        for player in players:
            if not isinstance(player, dict):
                continue
            player_id = player.get("id")
            name = sanitize_display_name(player.get("name"))
            if isinstance(player_id, str) and player_id and name:
                names[player_id] = name
    return names


def _name_for(
    player_id: Any, fallback_name: Any, names: Dict[str, str]
) -> Optional[str]:
    if isinstance(player_id, str) and player_id in names:
        return names[player_id]
    return sanitize_display_name(fallback_name)


def _verified_role(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    cleaned = sanitize_display_name(raw)
    if cleaned is None:
        return None
    role = cleaned.lower()
    if role in ALLOWED_ROLES:
        return role
    return None


def _selected_vote_target(
    payload: Dict[str, Any], names: Dict[str, str]
) -> Optional[str]:
    counts = payload.get("vote_counts")
    if not isinstance(counts, dict):
        return None
    tallies: List[tuple[str, int]] = []
    for target_id, count in counts.items():
        if not isinstance(target_id, str):
            continue
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            continue
        name = names.get(target_id)
        if name is not None:
            tallies.append((name, count))
    if not tallies:
        return None
    highest = max(count for _, count in tallies)
    winners = sorted(name for name, count in tallies if count == highest)
    if highest == 0 or len(winners) != 1:
        return None
    return winners[0]


def _round_table_prompt(vote_payload: Dict[str, Any], names: Dict[str, str]) -> str:
    parts = [VISUAL_BIBLE, "Interior round table immediately after a vote."]
    target = _selected_vote_target(vote_payload, names)
    if target:
        parts.append(
            f"The contestants' attention converges on {target}, the selected "
            "banishment target. Communicate the outcome only through gaze, gesture, "
            "and reaction. Show no ballots, paper, writing, names, numbers, or title cards."
        )
    return " ".join(parts)


def _banishment_prompt(payload: Dict[str, Any], names: Dict[str, str]) -> str:
    parts = [VISUAL_BIBLE, "Castle round table after the vote."]
    name = _name_for(payload.get("player_id"), payload.get("player_name"), names)
    if name:
        parts.append(f"Banished contestant: {name}.")
    role = _verified_role(payload.get("role"))
    if role:
        parts.append(f"Verified revealed role: {role}.")
    return " ".join(parts)


def _turret_prompt(payload: Dict[str, Any], names: Dict[str, str]) -> str:
    parts = [VISUAL_BIBLE]
    name = _name_for(payload.get("player_id"), payload.get("player_name"), names)
    if name:
        parts.append(
            f"Contestant {name} is absent; an empty place setting implies "
            "they did not return."
        )
    else:
        parts.append(
            "A contestant is absent; an empty place setting implies they did not return."
        )
    parts.append("No violence.")
    return " ".join(parts)


def compile_visual_plan(events: List[GameEvent]) -> ReplayPlan:
    """Compile a three-clip visual plan from a complete vote/banish/murder day."""
    trio = select_latest_complete_day(events)
    session_ids = {
        trio.vote.event.session_id,
        trio.banishment.event.session_id,
        trio.murder.event.session_id,
    }
    if len(session_ids) != 1:
        raise ValueError("mixed session ids in selected events")
    session_id = trio.vote.event.session_id
    replay_id = f"{session_id}-day-{trio.day:02d}"
    names = _player_names(events, session_id)
    prompts = (
        _round_table_prompt(trio.vote.event.payload, names),
        _banishment_prompt(trio.banishment.event.payload, names),
        _turret_prompt(trio.murder.event.payload, names),
    )
    source_ids = (
        [trio.vote.provenance_id],
        [trio.banishment.provenance_id],
        [trio.murder.provenance_id],
    )
    scenes = []
    for (scene_id, title), prompt, source_event_ids in zip(
        SCENE_SPECS, prompts, source_ids
    ):
        scenes.append(
            ReplayScene(
                scene_id=scene_id,
                title=title,
                prompt=prompt,
                duration_seconds=SCENE_DURATION,
                resolution=SCENE_RESOLUTION,
                aspect_ratio=SCENE_ASPECT,
                seed=scene_seed(replay_id, scene_id),
                source_event_ids=source_event_ids,
            )
        )
    return ReplayPlan(
        project=PROJECT,
        replay_id=replay_id,
        max_cost_usd=MAX_COST_USD,
        synthetic_media=True,
        continuity_mode="previous-last-frame",
        scenes=scenes,
    )

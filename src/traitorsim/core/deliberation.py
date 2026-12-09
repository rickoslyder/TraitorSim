"""Engine-owned structure for public Round Table deliberation.

Everything here is deterministic and reads only public facts:

* ``speaking_order``: a per-day seeded shuffle of the living speakers, so the
  opener is not always the lowest player ID (the seven-game review found
  ID-ordered openers were banished far more often than chance).
* ``public_record_summary``: a compact, role-safe record of earlier days
  (murders discovered at breakfast, banishments with any publicly revealed
  role, pardons, and who voted for whom). It is built only from
  ``GameState.public_day_record`` and published ballot rounds, never from
  roles, private knowledge, directives or murder decisions.
* ``overused_phrases``: openers and 4-grams already repeated today, so a
  speaker can be asked not to reuse them.
* ``find_tool_internals`` / ``sanitise_public_text``: public words must not
  quote tool internals (suspicion scores, statement IDs). The
  engine asks once more with feedback, then strips what remains.
"""

from __future__ import annotations

import random
import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Mapping, Sequence

# Speech tics that recurred in every reviewed game (docs/playtests/
# 2026-11-haiku55-review.md). Always offered as phrases to avoid.
KNOWN_OVERUSED_PHRASES = (
    "Fair challenge",
    "I'll own it",
    "and you still haven't",
)

# Votes shown per earlier day are capped so the summary stays compact late in
# a season; murders, banishments and pardons are always listed in full.
SUMMARY_VOTE_DAYS = 4


def speaking_order(player_ids: Iterable[str], seed: int, day: int) -> List[str]:
    """Deterministic per-day speaking order for ``player_ids``.

    The input is sorted first, so the result depends only on the set of IDs,
    the game seed and the day.
    """
    ordered = sorted(player_ids)
    random.Random(f"traitorsim-speaking-order:{seed}:{day}").shuffle(ordered)
    return ordered


def _ballot_lines(rounds: Sequence[Mapping[str, Any]], names: Mapping[str, str]) -> List[str]:
    lines = []
    for record in rounds:
        by_target: Dict[str, List[str]] = {}
        for ballot in record.get("ballots", []):
            voter = names.get(ballot.get("voter_id"), ballot.get("voter_id"))
            target = names.get(ballot.get("target_id"), ballot.get("target_id"))
            by_target.setdefault(str(target), []).append(str(voter))
        if not by_target:
            continue
        parts = [
            f"{target} <- {', '.join(sorted(voters))} ({len(voters)})"
            for target, voters in sorted(
                by_target.items(), key=lambda item: (-len(item[1]), item[0])
            )
        ]
        label = "Runoff votes" if record.get("round_type") == "runoff" else "Votes"
        lines.append(f"  {label}: " + "; ".join(parts))
    return lines


def public_record_summary(game_state: Any) -> str:
    """Role-safe summary of everything already public before this speech.

    Sources: ``public_day_record`` (breakfast murder reveals, Round Table
    results with the role only when it was publicly revealed, pardons) and
    the published ordinary/runoff ballot rounds of earlier days. Today's
    breakfast reveal is included; today's ballots have not happened yet.
    """
    today = game_state.day
    names = {player.id: player.name for player in getattr(game_state, "players", [])}
    events = [
        entry
        for entry in getattr(game_state, "public_day_record", [])
        if isinstance(entry.get("day"), int) and entry["day"] <= today
    ]
    rounds = [
        record
        for record in getattr(game_state, "ballot_round_history", [])
        if isinstance(record.get("day"), int)
        and record["day"] < today
        and record.get("round_type") in ("ordinary", "runoff")
    ]
    days = sorted({e["day"] for e in events} | {r["day"] for r in rounds})
    if not days:
        return "Nothing has happened at a Round Table or breakfast yet."
    vote_days = set(days[-SUMMARY_VOTE_DAYS:])
    lines: List[str] = []
    for day in days:
        for entry in (e for e in events if e["day"] == day):
            kind = entry.get("kind")
            name = entry.get("player_name", "")
            if kind == "murder_revealed":
                lines.append(f"Day {day} breakfast: {name} had been murdered.")
            elif kind == "no_murder":
                lines.append(f"Day {day} breakfast: nobody was murdered overnight.")
            elif kind == "shield_blocked_murder":
                who = f"{name}'s Shield" if name else "a Shield (holder not named)"
                lines.append(
                    f"Day {day} breakfast: nobody died; {who} stopped the Traitors' murder. "
                    "The Traitors chose that player as last night's target."
                )
            elif kind == "shield_announced":
                lines.append(f"Day {day} mission: {name} announced they won a Shield.")
            elif kind == "pardon":
                lines.append(
                    f"Day {day} Round Table: the vote fell on {name}, who was pardoned "
                    "and stayed (no role revealed)."
                )
            elif kind == "mission":
                outcome = "succeeded" if entry.get("succeeded") else "failed"
                line = f"Day {day} mission: {outcome}, ${entry.get('earnings', 0):,.0f} added to the pot."
                if name:
                    line += f" {name} struggled most."
                lines.append(line)
            elif kind == "banishment":
                role = entry.get("revealed_role")
                outcome = (
                    f"revealed as {str(role).upper()}" if role else "role not revealed"
                )
                lines.append(f"Day {day} Round Table: {name} was banished, {outcome}.")
        if day in vote_days:
            lines.extend(
                _ballot_lines([r for r in rounds if r["day"] == day], names)
            )
    # The record vs revealed roles leads (salience only: same public facts,
    # previously buried after the day-by-day log).
    track = _track_record_lines(game_state, events, rounds, names)
    if track:
        lines = [*track, "", "Day by day:", *lines]
    return "\n".join(lines)


def breakfast_headline(game_state: Any) -> str:
    """Today's breakfast news only, so it reads as this morning's headline.

    The same facts already sit in ``public_record_summary`` among the whole
    game's history; every contestant saw them at breakfast today. Nothing
    new or hidden is added.
    """
    today = game_state.day
    lines = [
        line
        for line in public_record_summary(game_state).splitlines()
        if line.startswith(f"Day {today} breakfast:")
    ]
    return " ".join(line.split(": ", 1)[1] for line in lines)


def _track_record_lines(
    game_state: Any,
    events: Sequence[Mapping[str, Any]],
    rounds: Sequence[Mapping[str, Any]],
    names: Mapping[str, str],
) -> List[str]:
    """Whole-game voting record against publicly revealed roles.

    On the show the strongest Faithful evidence is who voted for (or away
    from) a player later revealed as a Traitor. Only banishments with a
    publicly revealed role count; nothing hidden is used.
    """
    revealed = {
        (e["day"], e.get("player_id")): e.get("revealed_role")
        for e in events
        if e.get("kind") == "banishment" and e.get("revealed_role")
    }
    if not revealed:
        return []
    living = {
        player.id
        for player in getattr(game_state, "players", [])
        if getattr(player, "alive", False)
    }
    on_traitor: Dict[str, int] = {}
    on_faithful: Dict[str, int] = {}
    away_from_traitor: Dict[str, int] = {}
    traitor_days = 0
    for record in rounds:
        day = record["day"]
        banished = [pid for (d, pid), _ in revealed.items() if d == day]
        if not banished:
            continue
        role = str(revealed[(day, banished[0])]).lower()
        traitor_days += role == "traitor"
        for ballot in record.get("ballots", []):
            voter, target = ballot.get("voter_id"), ballot.get("target_id")
            if voter not in living or target is None:
                continue
            if target == banished[0]:
                bucket = on_traitor if role == "traitor" else on_faithful
                bucket[voter] = bucket.get(voter, 0) + 1
            elif role == "traitor":
                away_from_traitor[voter] = away_from_traitor.get(voter, 0) + 1
    if not (on_traitor or on_faithful or away_from_traitor):
        return []
    rows = []
    for pid in sorted(living, key=lambda p: names.get(p, p)):
        t, f, a = on_traitor.get(pid, 0), on_faithful.get(pid, 0), away_from_traitor.get(pid, 0)
        if t or f or a:
            rows.append(
                f"  {names.get(pid, pid)}: voted for revealed Traitors {t}, "
                f"for revealed Faithfuls {f}, elsewhere when a Traitor went {a}"
            )
    header = (
        f"Voting record vs revealed roles (whole game, living players; "
        f"{traitor_days} Traitor banishment(s) so far):"
    )
    return [header, *rows]


_WORD = re.compile(r"[a-z']+")


def _words(text: str) -> List[str]:
    return _WORD.findall(text.lower().replace("’", "'"))


def overused_phrases(texts: Iterable[str], *, limit: int = 6) -> List[str]:
    """Openers (first two words) and 4-grams used in two or more of ``texts``."""
    openers: Counter = Counter()
    grams: Counter = Counter()
    for text in texts:
        words = _words(text or "")
        if len(words) >= 2:
            openers[" ".join(words[:2])] += 1
        grams.update({" ".join(words[i : i + 4]) for i in range(len(words) - 3)})
    repeated = [(n, p) for p, n in openers.items() if n >= 2]
    repeated += [(n, p) for p, n in grams.items() if n >= 2]
    repeated.sort(key=lambda item: (-item[0], -len(item[1]), item[1]))
    seen: List[str] = []
    for _count, phrase in repeated:
        if not any(phrase in kept or kept in phrase for kept in seen):
            seen.append(phrase)
        if len(seen) >= limit:
            break
    return seen


def phrases_to_avoid(texts: Iterable[str]) -> List[str]:
    """Today's repeats first, then the known house tics, without duplicates."""
    phrases = overused_phrases(texts)
    lowered = [p.lower() for p in phrases]
    for tic in KNOWN_OVERUSED_PHRASES:
        if tic.lower() not in lowered:
            phrases.append(tic)
    return phrases


# --- tool internals in public words --------------------------------------

_STATEMENT_ID = re.compile(
    r"\b(?:roundtable-day-\d+-)?statement[-_ ](?:id[-_ ]?)?#?\d+\b", re.IGNORECASE
)
_LINE_REF = re.compile(
    r"\b(line|statement|comment|point|remark|message|accusation|defen[cs]e)\s+"
    r"(?:at|number|no\.?|#)\s*#?\d+\b",
    re.IGNORECASE,
)
# Zero-padded sequence numbers as the tools print them ("your line at 003").
_PADDED_REF = re.compile(r"(?:\bat\s+)?\b0\d{2}\b")
# A bare score such as 0.55, .7 or 1.0 (not money such as £2.50 or 10.5).
_DECIMAL_SCORE = re.compile(
    r"(?:\s*\b(?:at|of|to|around|about|is)\s+|\s*[=:]\s*)?\(?"
    r"(?<![\w£$€.,])(?:0?\.\d{1,3}|1\.0{1,3})(?![\d.%])\)?"
)
_SCORE_WORDS = re.compile(
    r"\b(suspicion|trust)\s+(?:score|level|rating|value)s?\b", re.IGNORECASE
)
_SCORE_PERCENT = re.compile(
    r"\b(suspicion|trust|suspect)\b[^.!?]{0,40}?\b\d{1,3}\s?%", re.IGNORECASE
)


def find_tool_internals(text: str) -> List[str]:
    """Labels for tool internals quoted in public ``text``.

    Only tool internals are policed. What a player chooses to say about their
    own motives (even something self-incriminating) is play, not a leak, and
    is left alone; Traitors are warned off it in private guidance instead.
    """
    if not isinstance(text, str):
        return []
    issues = []
    if _STATEMENT_ID.search(text) or _LINE_REF.search(text) or _PADDED_REF.search(text):
        issues.append("statement_id")
    if (
        _DECIMAL_SCORE.search(text)
        or _SCORE_WORDS.search(text)
        or _SCORE_PERCENT.search(text)
    ):
        issues.append("suspicion_score")
    return issues


def sanitise_public_text(text: str) -> str:
    """Strip tool internals from public words; keep everything else.

    Statement references become "earlier"; numeric scores are removed.
    """
    if not isinstance(text, str):
        return text
    out = _STATEMENT_ID.sub("an earlier statement", text)
    out = _LINE_REF.sub(lambda m: f"earlier {m.group(1)}", out)
    out = _PADDED_REF.sub("", out)
    out = _SCORE_PERCENT.sub(lambda m: m.group(1), out)
    out = _SCORE_WORDS.sub(lambda m: m.group(1), out)
    out = _DECIMAL_SCORE.sub("", out)
    out = re.sub(r"\(\s*\)", "", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\s+([,.;:!?])", r"\1", out)
    return out.strip()


PUBLIC_SPEECH_RULES = (
    "Speak as a person at the table. Never quote numbers from your tools "
    "(suspicion scores such as 0.55), statement IDs or sequence numbers "
    "(such as 003). Refer to people by name and to earlier remarks by who "
    "said them and what they said."
)


# --- show-calibrated speech length -----------------------------------------
#
# Calibrated against 255 aired episodes' subtitles aligned to TraitorBase
# vote grids (docs/playtests/2026-11-show-spirit-calibration.md). On the
# show a vote explanation is about 22 words (10th-90th percentile 16-40):
# a name, a softener, one reason. Round Table turns are mostly short (median
# about 30 words) with a long tail of defences. The F1 games ran 63-word
# ballots and uniformly medium 66-word turns. Budgets are soft: an over-long
# submission is refused once with feedback, and a second is accepted as is.

BALLOT_WORD_BUDGET = 25
# Refused once above this many words.
BALLOT_WORD_LIMIT = 40

BALLOT_SPEECH_STYLE = (
    "Say it the way contestants do on the show: the person's name, maybe a "
    "short apology or softener, then one reason, in one or two short "
    f"sentences (about {BALLOT_WORD_BUDGET} words at most). Honest doubt is "
    "fine (\"it's a gut feeling\", \"I've got nothing concrete\"). Do not "
    "summarise the whole debate."
)

BALLOT_INDEPENDENCE = (
    "Vote your own read, not the room's. On the show, votes usually split "
    "across three or more names: people vote for whoever they personally "
    "doubt, for someone who came for them, or stick with their own suspect "
    "when the table swings elsewhere. Only join the popular name if you "
    "genuinely share the suspicion."
)

TURN_BUDGETS = {"short": 20, "medium": 45, "long": 80, "speech": 160}

TURN_STYLE = {
    "short": (
        "one line, as people speak at the table: a pointed question, a jab, "
        "or backing someone else's point"
    ),
    "medium": "two or three sentences making one point",
    "long": (
        "take the floor properly: this is a full speech, but keep it spoken, "
        "not a written argument"
    ),
    "speech": (
        "the room has turned on you, so fight for your life: a long, emotional, "
        "spoken defence. Answer each accuser by name, go back over the days, "
        "turn it on someone else if you believe it"
    ),
}

# Rapid back-and-forth after the defences: an accuser and the accused trade
# short lines. Bounded so a Round Table stays a scene, not a debate.
MAX_EXCHANGES = 3

TABLE_TEXTURE = (
    "Real Round Tables are messy. Faithfuls do not know who the Traitors are: "
    "gut reads, hunches, grudges from breakfast or the mission, and plain "
    "mistakes are all normal. Someone who has said very little can be called "
    "out for being quiet."
)


def accusation_tally(transcript: Iterable[Mapping[str, Any]]) -> str:
    """Public running tally of who has been named so far this Round Table."""
    named: Dict[str, List[str]] = {}
    for statement in transcript:
        if statement.get("stage") != "accusation":
            continue
        named.setdefault(statement.get("subject_name", "?"), []).append(
            statement.get("speaker_name", "?")
        )
    if not named:
        return "Nobody has been named yet."
    ranked = sorted(named.items(), key=lambda item: (-len(item[1]), item[0]))
    return "; ".join(
        f"{name} named by {len(by)} ({', '.join(by)})" for name, by in ranked
    )


def exchange_pairs(
    transcript: List[Mapping[str, Any]], seed: int, day: int
) -> List[tuple]:
    """Seeded (accuser_id, accused_id, accusation_statement_id) pairs.

    Only accused players who defended themselves are eligible; the most
    accused go first, and each accused gets at most one exchange.
    """
    defended = {
        s.get("speaker_id") for s in transcript if s.get("stage") == "defence"
    }
    by_accused: Dict[str, List[Mapping[str, Any]]] = {}
    for statement in transcript:
        if statement.get("stage") == "accusation" and statement.get("subject_id") in defended:
            by_accused.setdefault(statement["subject_id"], []).append(statement)
    rng = random.Random(f"traitorsim-exchanges:{seed}:{day}")
    ranked = sorted(by_accused, key=lambda pid: (-len(by_accused[pid]), pid))
    pairs = []
    for accused_id in ranked[:MAX_EXCHANGES]:
        accusation = rng.choice(by_accused[accused_id])
        pairs.append((accusation["speaker_id"], accused_id, accusation["statement_id"]))
    return pairs


def turn_length(
    personality: Mapping[str, Any] | None,
    stage: str,
    accusation_count: int,
    seed: int,
    day: int,
    speaker_id: str,
) -> str:
    """Deterministic length bucket (short / medium / long / speech) for one turn.

    Accusations are mostly short; extraverts draw medium and long turns more
    often, quiet players almost never. A defence scales with the pressure:
    three or more accusers earn a full speech, two a long defence, a single
    accusation a short or medium reply.
    """
    try:
        extraversion = float((personality or {}).get("extraversion", 0.5))
    except (TypeError, ValueError):
        extraversion = 0.5
    extraversion = min(1.0, max(0.0, extraversion))
    if stage == "defence":
        if accusation_count >= 3:
            return "speech"
        if accusation_count == 2:
            return "long"
    rng = random.Random(f"traitorsim-turn-length:{seed}:{day}:{stage}:{speaker_id}")
    roll = rng.random()
    if stage == "defence":
        return "medium" if roll < 0.3 + 0.5 * extraversion else "short"
    p_long = 0.02 + 0.16 * extraversion
    p_medium = 0.12 + 0.30 * extraversion
    if roll < p_long:
        return "long"
    if roll < p_long + p_medium:
        return "medium"
    return "short"


def word_count(text: Any) -> int:
    return len(re.findall(r"[A-Za-z0-9'’-]+", text)) if isinstance(text, str) else 0


def turn_word_limit(budget: int) -> int:
    """Words above which a turn is refused once: half again over budget."""
    return int(budget * 1.5) + 5


def quiet_players(
    history: Iterable[Mapping[str, Any]], alive: Mapping[str, str], *, limit: int = 2
) -> List[str]:
    """Names of the living players who have said least at earlier Round Tables."""
    if not alive:
        return []
    counts = {pid: 0 for pid in alive}
    for statement in history:
        pid = statement.get("speaker_id")
        if pid in counts:
            counts[pid] += word_count(statement.get("text"))
    if not any(counts.values()):
        return []
    ranked = sorted(counts, key=lambda pid: (counts[pid], pid))
    return [alive[pid] for pid in ranked[:limit]]

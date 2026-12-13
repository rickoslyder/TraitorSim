#!/usr/bin/env python3
"""Score sim games' Round Table speech and votes against the aired show.

Reads ``events.jsonl`` from each game directory and compares with the
subtitle/vote-grid calibration in
docs/playtests/2026-11-show-spirit-calibration.md, re-based 2026-12 onto the
10 seasons with public vote grids (see SHOW below).

Usage: scripts/show_calibration_gate.py data/sessions/game_A data/sessions/game_B ...
Exit status 1 if any gate fails.
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

# Speech/pile-on reference values: subtitle-aligned rounds from the same 10
# seasons as the vote references (2026-12-13, scripts/show_speech_alignment.py,
# snapshot data/reference_show_speech_metrics.json). 86 of 119 rounds
# name-verified (ballot median 25.9; five-season rerun 23.3 vs old 22).
# Turn length is NOT re-based: subtitle turn splitting is method-sensitive
# (per-speaker split 13 words, gap-only split 44), so the five-season
# 30 / p90 142 stay as the legacy reference and the <=45 gate is unchanged.
# Superseded five-season values: ballot 22, unanimous 1/45.
SHOW = {
    "ballot_words_median": 26,
    "turn_words_median": 30,
    "turn_words_p90": 142,
    "unanimous_share": 2 / 86,
    "distinct_targets_median": 3,
    # Vote-grid (TraitorBase) x Wikipedia roles, recruit timing respected,
    # non-final Round Tables, ALL 10 seasons with public vote grids (UK S1-S4,
    # UK Celebrity S1-S2, US S1-S4; 2026-12-11): Faithful votes on a current
    # Traitor 225/895 = 0.25 (per-season 0.09-0.39, quartiles 0.20/0.26/0.29);
    # Traitor-on-Traitor 56/227 = 0.25. Snapshot data/reference_show_vote_metrics.json.
    # Superseded: 4-season values 0.32 / 0.28.
    "faithful_accuracy": 0.25,
    "traitor_on_traitor": 0.25,
}

# Outcome is a sanity warning only, never a gate: the winner should fall out of
# show-like play. Reference is franchise-wide, NOT the five calibration seasons:
# 66 Traitor wins / 108 decided seasons (61%) across every completed version
# listed on Wikipedia "The Traitors" (fetched 2026-12-11; one no-winner season
# excluded). English-language versions only: 13/22 (59%). Snapshot in
# data/reference_traitors_franchise_winners.json.
SHOW_TRAITOR_WIN_SHARE = 0.61
TRAITOR_WIN_WARN = (0.20, 0.70)

GATES = {
    # name: (description, test)
    "ballot_words_median": ("vote explanation median words in 15-35", lambda v: 15 <= v <= 35),
    "turn_words_median": ("Round Table turn median words <= 45", lambda v: v <= 45),
    "turn_spread": ("turn p90 / median >= 2.5 (short turns, long tail)", lambda v: v >= 2.5),
    "unanimous_share": ("rounds with >=90% on one name <= 10%", lambda v: v <= 0.10),
    "distinct_targets_median": ("distinct names per vote, median >= 3", lambda v: v >= 3),
    "faithful_accuracy": ("Faithful votes on a current Traitor in 0.20-0.35", lambda v: 0.20 <= v <= 0.35),
    "traitor_on_traitor": ("Traitor votes on a fellow Traitor in 0.13-0.35", lambda v: 0.13 <= v <= 0.35),
}

WORD = re.compile(r"[A-Za-z0-9'’-]+")


def words(text: object) -> int:
    return len(WORD.findall(text)) if isinstance(text, str) else 0


def pct(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def measure(game_dirs: list[Path]) -> dict[str, Any]:
    turns: list[int] = []
    ballots: list[int] = []
    rounds: list[tuple[float, int]] = []
    for game in game_dirs:
        for line in (game / "events.jsonl").open():
            event = json.loads(line)
            kind = event.get("type")
            payload = event.get("payload") or {}
            if kind == "roundtable_statement":
                turns.append(words(payload.get("text")))
            elif kind == "ballot_round_published":
                for item in payload.get("ballot_round", {}).get("public_explanations", []):
                    ballots.append(words(item.get("explanation")))
            elif kind == "vote_completed":
                counts = [c for c in (payload.get("vote_counts") or {}).values() if c]
                if counts:
                    rounds.append((max(counts) / sum(counts), len(counts)))
    out: dict[str, Any] = {
        "games": len(game_dirs),
        "n_turns": len(turns),
        "n_ballots": len(ballots),
        "n_rounds": len(rounds),
    }
    if ballots:
        out["ballot_words_median"] = statistics.median(ballots)
        out["ballot_words_p90"] = pct(ballots, 0.9)
    if turns:
        out["turn_words_median"] = statistics.median(turns)
        out["turn_words_p90"] = pct(turns, 0.9)
        out["turn_words_max"] = max(turns)
        out["turn_spread"] = round(out["turn_words_p90"] / max(1, out["turn_words_median"]), 2)
    if rounds:
        out["unanimous_share"] = round(sum(s >= 0.9 for s, _ in rounds) / len(rounds), 3)
        out["distinct_targets_median"] = statistics.median(k for _, k in rounds)
    out.update(measure_reasoning(game_dirs))
    return out


SHIELD = re.compile(r"shield", re.I)


def _roles(game: Path) -> tuple[dict[str, str], dict[str, int]]:
    """Final roles plus the night each recruited Traitor turned (host audit)."""
    audit_path = game / "host_audit.json"
    if not audit_path.is_file():
        return {}, {}
    audit = json.loads(audit_path.read_text())
    roles = {p["id"]: p["role"] for p in audit.get("roster", [])}
    turned: dict[str, int] = {}
    for record in audit.get("recruitment_history", []) or []:
        if not isinstance(record, dict) or not record.get("decision"):
            continue
        directive = record.get("directive") or {}
        night = directive.get("night") or (record.get("murder_resolution") or {}).get("day")
        if record.get("target_player_id") and isinstance(night, int):
            turned[record["target_player_id"]] = night
    return roles, turned


def measure_reasoning(game_dirs: list[Path]) -> dict[str, Any]:
    """Who votes for real Traitors, and whether Shield saves get discussed."""
    fv = ft = tv = tt = 0
    winners: list[str] = []
    save_tables = save_tables_talk = 0
    for game in game_dirs:
        roles, turned = _roles(game)
        if not roles:
            continue

        def traitor(pid: object, day: int) -> bool:
            return roles.get(pid) == "traitor" and turned.get(pid, 0) < day

        saves: set[int] = set()
        talk: Counter[int] = Counter()
        for line in (game / "events.jsonl").open():
            event = json.loads(line)
            kind, day = event.get("type"), event.get("day") or 0
            payload = event.get("payload") or {}
            if kind == "vote_completed":
                for voter, target in (payload.get("votes") or {}).items():
                    if target is None:
                        continue
                    if traitor(voter, day):
                        tv += 1
                        tt += traitor(target, day)
                    else:
                        fv += 1
                        ft += traitor(target, day)
            elif kind == "roundtable_statement" and SHIELD.search(payload.get("text") or ""):
                talk[day] += 1
            elif kind == "game_ended":
                winners.append(str(payload.get("winner")))
        audit = json.loads((game / "host_audit.json").read_text())
        saves = {
            e["day"] for e in audit.get("public_day_record", []) if e.get("kind") == "shield_blocked_murder"
        }
        save_tables += len(saves)
        save_tables_talk += sum(1 for d in saves if talk[d])
    out: dict[str, Any] = {}
    if fv:
        out["faithful_accuracy"] = round(ft / fv, 3)
    if tv:
        out["traitor_on_traitor"] = round(tt / tv, 3)
    if winners:
        out["traitor_win_share"] = round(winners.count("traitor") / len(winners), 3)
    out["shield_save_tables"] = save_tables
    out["shield_save_tables_discussed"] = save_tables_talk
    return out


def main(argv: list[str]) -> int:
    dirs = [Path(a) for a in argv]
    if not dirs or not all((d / "events.jsonl").is_file() for d in dirs):
        print(__doc__)
        return 2
    m = measure(dirs)
    print(json.dumps(m, indent=1))
    failed = 0
    for key, (desc, test) in GATES.items():
        value = m.get(key)
        ok = value is not None and test(value)
        failed += not ok
        ref = SHOW.get(key)
        print(f"{'PASS' if ok else 'FAIL'}  {desc}: sim {value}" + (f", show {ref:.3g}" if ref is not None else ""))
    share = m.get("traitor_win_share")
    if share is not None:
        lo, hi = TRAITOR_WIN_WARN
        flag = "ok  " if lo <= share <= hi else "WARN"
        print(f"{flag}  Traitor win share (sanity only, not a gate; {lo}-{hi}): sim {share} over {m['games']} games; franchise {SHOW_TRAITOR_WIN_SHARE} over 108 seasons")
    print(f"info  Round Tables after a Shield save that mention Shields: "
          f"{m.get('shield_save_tables_discussed')}/{m.get('shield_save_tables')}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

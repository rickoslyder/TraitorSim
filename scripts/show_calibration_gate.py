#!/usr/bin/env python3
"""Score sim games' Round Table speech and votes against the aired show.

Reads ``events.jsonl`` from each game directory and compares with the
subtitle/vote-grid calibration in
docs/playtests/2026-11-show-spirit-calibration.md (45 aligned show rounds).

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

# Show reference values, from 45 name-verified rounds (UK S2-S4, UK
# Celebrity S2, US S5) and the subtitle turns inside them.
SHOW = {
    "ballot_words_median": 22,
    "turn_words_median": 30,
    "turn_words_p90": 142,
    "unanimous_share": 1 / 45,
    "distinct_targets_median": 3,
}

GATES = {
    # name: (description, test)
    "ballot_words_median": ("vote explanation median words in 15-35", lambda v: 15 <= v <= 35),
    "turn_words_median": ("Round Table turn median words <= 45", lambda v: v <= 45),
    "turn_spread": ("turn p90 / median >= 2.5 (short turns, long tail)", lambda v: v >= 2.5),
    "unanimous_share": ("rounds with >=90% on one name <= 10%", lambda v: v <= 0.10),
    "distinct_targets_median": ("distinct names per vote, median >= 3", lambda v: v >= 3),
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
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

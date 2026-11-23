#!/usr/bin/env python3
"""Regenerate the checked-in WORLD_BIBLE.md (or any season's bible) from layers.

    python scripts/generate_world_bible.py                 # uk_s3 -> WORLD_BIBLE.md
    python scripts/generate_world_bible.py ie_s2 out.md     # any runnable ruleset
    python scripts/generate_world_bible.py --check          # fail if WORLD_BIBLE.md is stale

The engine composes its own bible per game; this file is a reference copy for
humans and for deployments that pin ``world_bible_path``.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from traitorsim.core.rulesets import resolve_ruleset
from traitorsim.world.bible import compose_gm_bible


def main(argv: list[str]) -> int:
    check = "--check" in argv
    args = [a for a in argv if a != "--check"]
    ruleset_id = args[0] if args else "uk_s3"
    out = Path(args[1]) if len(args) > 1 else ROOT / "WORLD_BIBLE.md"
    text = compose_gm_bible(resolve_ruleset(ruleset_id)).text
    if check:
        if not out.is_file() or out.read_text(encoding="utf-8") != text:
            print(f"{out} is stale; run scripts/generate_world_bible.py", file=sys.stderr)
            return 1
        print(f"{out} is up to date")
        return 0
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out} ({ruleset_id}, {len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

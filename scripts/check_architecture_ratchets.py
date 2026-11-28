#!/usr/bin/env python3
"""Architecture hardening CI ratchets for TraitorSim.

Enforces non-regression across:
  1. Single-owner Python state writes (`.phase =` and `.alive =` inside `src/traitorsim/`)
  2. Explicit TypeScript `any` ceiling inside `traitorsim-ui/frontend/src/` (ratcheted to 0)
  3. TLA+ `Models:` header path integrity for every `.tla` file in `formal/tla/`
  4. Lean 4 generated state table drift (`scripts/export_state_tables.py --check`)
  5. Lean 4 zero-`sorry` proof integrity across `formal/lean/`
  6. Python <-> TypeScript canonical phase & runner status contract sync
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src" / "traitorsim"
FRONTEND_SRC = REPO_ROOT / "traitorsim-ui" / "frontend" / "src"
TLA_DIR = REPO_ROOT / "formal" / "tla"
LEAN_DIR = REPO_ROOT / "formal" / "lean"

# Single allowed owner file for GameState.phase and Player.alive assignments
STATE_OWNER_REL = Path("src/traitorsim/core/game_state.py")

# Ratchet ceilings (hardened to 0)
MAX_NON_OWNER_PHASE_WRITES = 0
MAX_NON_OWNER_ALIVE_WRITES = 0
MAX_TS_EXPLICIT_ANY = 0

PHASE_WRITE_RE = re.compile(r"\.phase\s*=(?!=)")
ALIVE_WRITE_RE = re.compile(r"\.alive\s*=(?!=)")
TS_ANY_RE = re.compile(r"(?::\s*any\b|\bas\s+any\b|<any(?:\s*,|\s*>)|,\s*any\s*>)")
LEAN_SORRY_RE = re.compile(r"\bsorry\b")


def check_non_owner_state_writes() -> list[str]:
    errors: list[str] = []
    phase_violations: list[str] = []
    alive_violations: list[str] = []

    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        rel = py_file.relative_to(REPO_ROOT)
        if rel == STATE_OWNER_REL:
            continue
        for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            code_part = line.split("#", 1)[0]
            if PHASE_WRITE_RE.search(code_part):
                phase_violations.append(f"{rel}:{lineno}: {line.strip()}")
            if ALIVE_WRITE_RE.search(code_part):
                alive_violations.append(f"{rel}:{lineno}: {line.strip()}")

    if len(phase_violations) > MAX_NON_OWNER_PHASE_WRITES:
        errors.append(
            f"Non-owner `.phase =` writes: {len(phase_violations)} > ceiling {MAX_NON_OWNER_PHASE_WRITES}\n  "
            + "\n  ".join(phase_violations)
        )
    if len(alive_violations) > MAX_NON_OWNER_ALIVE_WRITES:
        errors.append(
            f"Non-owner `.alive =` writes: {len(alive_violations)} > ceiling {MAX_NON_OWNER_ALIVE_WRITES}\n  "
            + "\n  ".join(alive_violations)
        )

    print(
        f"[ratchet] non-owner .phase= writes: {len(phase_violations)}/{MAX_NON_OWNER_PHASE_WRITES}"
    )
    print(
        f"[ratchet] non-owner .alive= writes: {len(alive_violations)}/{MAX_NON_OWNER_ALIVE_WRITES}"
    )
    return errors


def check_ts_explicit_any() -> list[str]:
    errors: list[str] = []
    hits: list[str] = []

    for ts_file in sorted(FRONTEND_SRC.rglob("*.ts*")):
        if not ts_file.suffix in (".ts", ".tsx"):
            continue
        rel = ts_file.relative_to(REPO_ROOT)
        for lineno, line in enumerate(ts_file.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.lstrip()
            if stripped.startswith("//") or stripped.startswith("*"):
                continue
            code_part = line.split("//", 1)[0]
            if TS_ANY_RE.search(code_part):
                hits.append(f"{rel}:{lineno}: {line.strip()}")

    if len(hits) > MAX_TS_EXPLICIT_ANY:
        errors.append(
            f"Explicit TS `any` count: {len(hits)} > ceiling {MAX_TS_EXPLICIT_ANY}\n  "
            + "\n  ".join(hits)
        )
    print(f"[ratchet] TS explicit any: {len(hits)}/{MAX_TS_EXPLICIT_ANY}")
    return errors


def check_tla_models_headers() -> list[str]:
    errors: list[str] = []
    tla_files = [
        f for f in sorted(TLA_DIR.glob("*.tla")) if "_TTrace_" not in f.name
    ]
    if not tla_files:
        return ["No .tla specs found in formal/tla/"]

    total_paths = 0
    for tla_file in tla_files:
        text = tla_file.read_text(encoding="utf-8")
        match = re.search(r"Models:\s*(.+)", text)
        if not match:
            errors.append(f"{tla_file.relative_to(REPO_ROOT)} missing 'Models:' header")
            continue
        raw_paths = [p.strip() for p in match.group(1).split(",") if p.strip()]
        if not raw_paths:
            errors.append(f"{tla_file.relative_to(REPO_ROOT)} has empty 'Models:' list")
            continue
        for rel_str in raw_paths:
            total_paths += 1
            target = REPO_ROOT / rel_str
            if not target.exists():
                errors.append(
                    f"{tla_file.relative_to(REPO_ROOT)} references missing file in Models: {rel_str}"
                )

        # Ensure both Fixed and Buggy configs exist
        stem = tla_file.stem
        fixed_cfg = TLA_DIR / f"{stem}_Fixed.cfg"
        buggy_cfgs = list(TLA_DIR.glob(f"{stem}_Buggy*.cfg"))
        if not fixed_cfg.exists():
            errors.append(f"Missing {fixed_cfg.relative_to(REPO_ROOT)}")
        if not buggy_cfgs:
            errors.append(f"Missing {stem}_Buggy*.cfg in formal/tla/")

    print(
        f"[ratchet] TLA+ Models: headers verified ({len(tla_files)} specs, {total_paths} source paths)"
    )
    return errors


def check_lean_drift_and_sorry() -> list[str]:
    errors: list[str] = []
    # 1. Table drift check via export_state_tables.py --check
    res = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "export_state_tables.py"), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    if res.returncode != 0:
        errors.append(f"Lean state table drift:\n{res.stdout}{res.stderr}")
    else:
        print(f"[ratchet] Lean table drift check: {res.stdout.strip()}")

    # 2. Zero `sorry` check across all .lean files
    sorry_hits: list[str] = []
    lean_files = sorted(LEAN_DIR.rglob("*.lean"))
    if not lean_files:
        errors.append("No .lean files found under formal/lean/")
    for lf in lean_files:
        if ".lake" in lf.parts:
            continue
        rel = lf.relative_to(REPO_ROOT)
        for lineno, line in enumerate(lf.read_text(encoding="utf-8").splitlines(), start=1):
            code = line.split("--", 1)[0]
            # Skip block doc comments lines starting with whitespace or /-
            if code.lstrip().startswith("/-") or code.lstrip().startswith("-/"):
                continue
            # Ignore inline backtick documentation mentions like `sorry`
            code_no_ticks = re.sub(r"`[^`]*`", "", code)
            if LEAN_SORRY_RE.search(code_no_ticks):
                sorry_hits.append(f"{rel}:{lineno}: {line.strip()}")

    if sorry_hits:
        errors.append("Lean proofs contain `sorry`:\n  " + "\n  ".join(sorry_hits))
    print(f"[ratchet] Lean `sorry` count: {len(sorry_hits)}/0")
    return errors


def check_py_ts_canonical_sync() -> list[str]:
    errors: list[str] = []
    for p in (str(REPO_ROOT), str(REPO_ROOT / "src"), str(REPO_ROOT / "traitorsim-ui" / "backend")):
        if p not in sys.path:
            sys.path.insert(0, p)

    from traitorsim.core.enums import GamePhase
    from app.services.runner_manager import RunnerStatus

    canonical_ts = (FRONTEND_SRC / "types" / "canonical.ts").read_text(encoding="utf-8")

    # Verify all 5 day-cycle phases exist in CANONICAL_PHASES in canonical.ts
    m_phases = re.search(
        r"CANONICAL_PHASES\s*=\s*\[([^\]]+)\]", canonical_ts, re.MULTILINE
    )
    if not m_phases:
        return ["Could not locate CANONICAL_PHASES in canonical.ts"]
    ts_phases = re.findall(r"'([^']+)'", m_phases.group(1))
    py_day_phases = [
        "roundtable" if p == GamePhase.ROUNDTABLE else p.value
        for p in GamePhase
        if p not in (GamePhase.INIT, GamePhase.ENDED)
    ]
    if ts_phases != py_day_phases:
        errors.append(
            f"Canonical phase drift: Python={py_day_phases} vs TS={ts_phases}"
        )

    # Verify RUNNER_STATUSES matches Python RunnerStatus exactly
    m_statuses = re.search(
        r"RUNNER_STATUSES\s*=\s*\[([^\]]+)\]", canonical_ts, re.MULTILINE
    )
    if not m_statuses:
        return ["Could not locate RUNNER_STATUSES in canonical.ts"]
    ts_statuses = re.findall(r"'([^']+)'", m_statuses.group(1))
    py_statuses = [s.value for s in RunnerStatus]
    if ts_statuses != py_statuses:
        errors.append(
            f"RunnerStatus drift: Python={py_statuses} vs TS={ts_statuses}"
        )

    print(
        f"[ratchet] Python<->TS canonical sync: phases={len(ts_phases)}, runner_statuses={len(ts_statuses)}"
    )
    return errors


def main() -> int:
    errors: list[str] = []
    errors.extend(check_non_owner_state_writes())
    errors.extend(check_ts_explicit_any())
    errors.extend(check_tla_models_headers())
    errors.extend(check_lean_drift_and_sorry())
    errors.extend(check_py_ts_canonical_sync())

    if errors:
        print("\nARCHITECTURE RATCHET FAILURES:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print("\nALL ARCHITECTURE RATCHETS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

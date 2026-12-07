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

import argparse
from pathlib import Path
import re
import shutil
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
LEAN_FORBIDDEN_RE = re.compile(r"\b(sorry|admit|axiom|native_decide)\b")
LEAN_THEOREM_RE = re.compile(r"^\s*theorem\s+([A-Za-z_][A-Za-z0-9_']*)\b")
LEAN_NAMESPACE_RE = re.compile(r"^\s*namespace\s+([A-Za-z_][A-Za-z0-9_'.]*)\b")
LEAN_END_NAMESPACE_RE = re.compile(r"^\s*end\s+([A-Za-z_][A-Za-z0-9_'.]*)\b")
ALLOWED_LEAN_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}


def strip_lean_comments(source: str) -> str:
    """Strip Lean 4 `--` line comments and nested `/- ... -/` block comments, preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(source)
    block_depth = 0
    in_string = False

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if block_depth > 0:
            if ch == "/" and nxt == "-":
                block_depth += 1
                out.append("  ")
                i += 2
            elif ch == "-" and nxt == "/":
                block_depth -= 1
                out.append("  ")
                i += 2
            elif ch == "\n":
                out.append("\n")
                i += 1
            else:
                out.append(" ")
                i += 1
            continue

        if in_string:
            if ch == "\\" and i + 1 < n:
                out.append(ch)
                out.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_string = False
            out.append(ch)
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif ch == "/" and nxt == "-":
            block_depth = 1
            out.append("  ")
            i += 2
        elif ch == "-" and nxt == "-":
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
        else:
            out.append(ch)
            i += 1

    return "".join(out)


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


def _find_lake_binary() -> str | None:
    found = shutil.which("lake")
    if found:
        return found
    elan_lake = Path.home() / ".elan" / "bin" / "lake"
    if elan_lake.exists():
        return str(elan_lake)
    return None


def _extract_lean_theorems(stripped_source: str) -> list[str]:
    """Return fully-qualified theorem names from comment-stripped Lean source."""
    ns_stack: list[str] = []
    theorems: list[str] = []
    for line in stripped_source.splitlines():
        m_ns = LEAN_NAMESPACE_RE.match(line)
        if m_ns:
            ns_stack.append(m_ns.group(1))
            continue
        m_end = LEAN_END_NAMESPACE_RE.match(line)
        if m_end and ns_stack and ns_stack[-1] == m_end.group(1):
            ns_stack.pop()
            continue
        m_thm = LEAN_THEOREM_RE.match(line)
        if m_thm:
            prefix = ".".join(ns_stack)
            name = m_thm.group(1)
            theorems.append(f"{prefix}.{name}" if prefix else name)
    return theorems


def check_lean_drift_and_sorry(*, require_lean_axioms: bool = False) -> list[str]:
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

    # 2. Zero forbidden proof escapes (`sorry`, `admit`, `axiom`, `native_decide`)
    #    after accurately stripping `--` and nested `/- ... -/` comments.
    forbidden_hits: list[str] = []
    all_theorems: list[str] = []
    lean_files = sorted(LEAN_DIR.rglob("*.lean"))
    if not lean_files:
        errors.append("No .lean files found under formal/lean/")
    for lf in lean_files:
        if ".lake" in lf.parts:
            continue
        rel = lf.relative_to(REPO_ROOT)
        raw_text = lf.read_text(encoding="utf-8")
        stripped = strip_lean_comments(raw_text)
        raw_lines = raw_text.splitlines()
        for lineno, code_line in enumerate(stripped.splitlines(), start=1):
            if LEAN_FORBIDDEN_RE.search(code_line):
                orig = raw_lines[lineno - 1].strip() if lineno - 1 < len(raw_lines) else code_line.strip()
                forbidden_hits.append(f"{rel}:{lineno}: {orig}")
        if lf.name != "lakefile.lean":
            all_theorems.extend(_extract_lean_theorems(stripped))

    if forbidden_hits:
        errors.append(
            "Lean proofs contain forbidden constructs (`sorry`/`admit`/`axiom`/`native_decide`):\n  "
            + "\n  ".join(forbidden_hits)
        )
    print(f"[ratchet] Lean forbidden-token count (sorry/admit/axiom/native_decide): {len(forbidden_hits)}/0")

    # 3. Kernel-level `#print axioms` audit via `lake env lean`
    lake_bin = _find_lake_binary()
    if lake_bin is None:
        msg = "lake binary not found; cannot run kernel `#print axioms` check"
        if require_lean_axioms:
            errors.append(msg)
        else:
            print(f"[ratchet] Lean #print axioms audit: skipped ({msg})")
        return errors

    if not all_theorems:
        errors.append("No Lean theorems discovered for `#print axioms` audit")
        return errors

    snippet = "import TraitorSimFormal\n" + "\n".join(
        f"#print axioms {thm}" for thm in all_theorems
    ) + "\n"
    axiom_res = subprocess.run(
        [lake_bin, "env", "lean", "--stdin"],
        input=snippet,
        capture_output=True,
        text=True,
        cwd=str(LEAN_DIR),
    )
    if axiom_res.returncode != 0:
        errors.append(
            f"Lean `#print axioms` check failed (rc={axiom_res.returncode}):\n"
            f"{axiom_res.stdout}{axiom_res.stderr}"
        )
        return errors

    axiom_violations: list[str] = []
    verified_theorems: set[str] = set()
    for line in axiom_res.stdout.splitlines():
        m_none = re.match(r"^'([^']+)' does not depend on any axioms$", line.strip())
        if m_none:
            verified_theorems.add(m_none.group(1))
            continue
        m_deps = re.match(r"^'([^']+)' depends on axioms: \[([^\]]*)\]$", line.strip())
        if m_deps:
            thm_name = m_deps.group(1)
            verified_theorems.add(thm_name)
            axioms = [a.strip() for a in m_deps.group(2).split(",") if a.strip()]
            disallowed = [a for a in axioms if a not in ALLOWED_LEAN_AXIOMS]
            if disallowed:
                axiom_violations.append(f"{thm_name}: disallowed axioms {disallowed}")

    missing_theorems = [t for t in all_theorems if t not in verified_theorems]
    if missing_theorems:
        axiom_violations.append(f"Missing `#print axioms` output for: {missing_theorems}")
    if axiom_violations:
        errors.append("Lean kernel axiom audit failed:\n  " + "\n  ".join(axiom_violations))
    else:
        print(
            f"[ratchet] Lean `#print axioms` audit: {len(verified_theorems)}/{len(all_theorems)} theorems clean"
        )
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
    parser = argparse.ArgumentParser(description="Run TraitorSim architecture hardening ratchets.")
    parser.add_argument(
        "--require-lean-axioms",
        action="store_true",
        help="Fail if `lake` is unavailable for the kernel `#print axioms` check.",
    )
    args = parser.parse_args()

    errors: list[str] = []
    errors.extend(check_non_owner_state_writes())
    errors.extend(check_ts_explicit_any())
    errors.extend(check_tla_models_headers())
    errors.extend(check_lean_drift_and_sorry(require_lean_axioms=args.require_lean_axioms))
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

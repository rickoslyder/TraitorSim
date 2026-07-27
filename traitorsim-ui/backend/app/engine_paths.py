"""Shared TraitorSim engine-root discovery for backend services."""

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

DEFAULT_ENGINE_ROOT = Path("/app/engine")
LOCAL_DEVELOPMENT_ROOT = Path("/home/rkb/projects/TraitorSim")


def engine_root_candidates(
    *,
    environ: Mapping[str, str] | None = None,
    supplied: Iterable[Path] = (),
    cwd: Path | None = None,
) -> tuple[Path, ...]:
    """Return ordered, de-duplicated engine-root candidates."""
    env = os.environ if environ is None else environ
    configured = env.get("TRAITORSIM_ENGINE_ROOT", "").strip()
    current = Path.cwd() if cwd is None else cwd

    candidates = [
        Path(configured) if configured else DEFAULT_ENGINE_ROOT,
        LOCAL_DEVELOPMENT_ROOT,
        *supplied,
        current,
        current.parent,
    ]
    try:
        candidates.append(Path(__file__).resolve().parents[3])
    except IndexError:
        pass

    unique: list[Path] = []
    for candidate in candidates:
        candidate = Path(candidate)
        if candidate not in unique:
            unique.append(candidate)
    return tuple(unique)


def discover_engine_root(
    *,
    environ: Mapping[str, str] | None = None,
    supplied: Iterable[Path] = (),
    cwd: Path | None = None,
) -> Path:
    """Return the first root containing src/traitorsim, or fail explicitly."""
    candidates = engine_root_candidates(environ=environ, supplied=supplied, cwd=cwd)
    for root in candidates:
        if (root / "src" / "traitorsim").is_dir():
            return root

    checked = ", ".join(str(root) for root in candidates)
    raise RuntimeError(
        "TraitorSim engine root not found: no candidate contains "
        f"src/traitorsim (checked: {checked})"
    )

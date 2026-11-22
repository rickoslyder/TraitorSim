"""CLI: compile a three-clip visual replay plan from a session event log."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence, Union

from pydantic import ValidationError

from ..events.bus import EVENTS_FILENAME, EventBus
from .models import ReplayPlan
from .plan import compile_visual_plan

REQUIRED_SCENE_IDS = (
    "round-table-vote",
    "banishment-reveal",
    "turret-aftermath",
)


class PlanWriteError(ValueError):
    """Plan was not written because of a path or validation problem."""


def _validate_required_shape(plan: ReplayPlan) -> None:
    if plan.project != "traitorsim":
        raise PlanWriteError("invalid plan shape")
    if plan.synthetic_media is not True:
        raise PlanWriteError("invalid plan shape")
    if plan.max_cost_usd != 1.2:
        raise PlanWriteError("invalid plan shape")
    if [scene.scene_id for scene in plan.scenes] != list(REQUIRED_SCENE_IDS):
        raise PlanWriteError("invalid plan shape")
    for scene in plan.scenes:
        if scene.duration_seconds != 5:
            raise PlanWriteError("invalid plan shape")
        if scene.resolution != "768P" or scene.aspect_ratio != "16:9":
            raise PlanWriteError("invalid plan shape")
        if not scene.source_event_ids:
            raise PlanWriteError("invalid plan shape")


def write_visual_plan(
    session_dir: Union[str, Path],
    output: Union[str, Path],
    force: bool = False,
) -> ReplayPlan:
    """Compile events.jsonl into an atomic plan JSON file."""
    session_path = Path(session_dir)
    output_path = Path(output)
    events_path = session_path / EVENTS_FILENAME
    if output_path.resolve() == events_path.resolve():
        raise PlanWriteError("output path equals events path")

    events = EventBus.read_events(session_path)
    plan = compile_visual_plan(events)
    _validate_required_shape(plan)

    if output_path.exists() and not force:
        raise PlanWriteError("output exists")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(plan.model_dump(mode="json"), indent=2, ensure_ascii=False)
    tmp_path = output_path.with_name(output_path.name + ".tmp")
    tmp_path.write_text(payload + "\n", encoding="utf-8")
    tmp_path.replace(output_path)

    reloaded = ReplayPlan.model_validate_json(output_path.read_text(encoding="utf-8"))
    _validate_required_shape(reloaded)
    return reloaded


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile a three-clip TraitorSim visual replay plan."
    )
    parser.add_argument("--session-dir", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        write_visual_plan(args.session_dir, args.output, force=args.force)
    except ValidationError:
        print("invalid replay plan", file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

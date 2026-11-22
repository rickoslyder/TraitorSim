# Three-clip replay pilot

TraitorSim compiles a **deterministic visual replay plan** from an existing
session event log. It does not render media.

## Split of authority

| Layer | Responsibility |
|---|---|
| **TraitorSim** (`python -m traitorsim.replay.visual_plan`) | Authoritative event → plan compiler. Reads `events.jsonl`, selects one complete day, emits a versioned JSON plan. Never calls fal, never downloads media, never mutates game state. |
| **visual-renderer** | Interpretation / media layer. Consumes the plan, enforces the cost cap, and may generate synthetic clips. |

Generated clips are **synthetic reconstructions**, not recordings and not evidence.
They must never be written back into the game log, world snapshot, or session
directory as if they were game state.

## Complete day

The compiler uses `EventBus.read_events` and selects the **latest day** that
contains, in chronological log order and **without mixing days**:

1. `vote_completed`
2. `player_banished`
3. `player_murdered`

A later incomplete day does not displace an earlier complete day. If no complete
day exists, the CLI exits nonzero and writes no plan.

Provenance IDs are derived from the zero-based index in the **parsed** event
sequence: `<session_id>:event:<six-digit-index>`. The persisted `GameEvent`
schema is unchanged.

## Plan contract (pilot)

- `project`: `traitorsim`
- `replay_id`: `<session_id>-day-<two-digit-day>`
- `max_cost_usd`: `1.20`
- `synthetic_media`: `true`
- exactly three 5-second scenes: `round-table-vote`, `banishment-reveal`,
  `turret-aftermath`
- resolution `768P`, aspect `16:9`
- deterministic nonnegative 32-bit seeds from `replay_id` + `scene_id`
- portable renderer-safe identifiers only (`A-Z`, `a-z`, digits, `.`, `_`, `-`);
  mixed-session event trios fail closed
- `continuity_mode: previous-last-frame` chains each generated clip into the next
  through the shared renderer's H3 image-to-video path
- vote outcomes are expressed through gaze/gesture rather than generated ballots,
  names, numbers, or title cards; authoritative tallies remain in source events

Prompts are factual visual briefs with a shared visual bible (fictional Scottish
gothic castle, cinematic reality-competition reconstruction, anonymous wardrobe
palette, no captions/logos/on-screen text, no recognizable public figures,
clearly non-graphic). Event payloads are untrusted: only known scalars and
session player id/name mappings are used.

## Cost budget

visual-renderer prices this pilot at the **safe list rate of $0.08 per second**,
not a promotional rate.

```
3 scenes × 5 seconds × $0.08/s = $1.20
```

`max_cost_usd` is therefore `1.20`. That budget must be admitted; a lower cap
must fail closed with zero provider calls. TraitorSim only writes the plan; it
does not spend.

## CLI

```bash
python -m traitorsim.replay.visual_plan \
  --session-dir data/sessions/game_20260101_120000 \
  --output /tmp/traitorsim-day-02-plan.json
```

Refuse overwrite unless `--force` is passed. The output path must not equal the
session `events.jsonl` path. There are no provider or API flags.

```bash
python -m traitorsim.replay.visual_plan \
  --session-dir data/sessions/game_20260101_120000 \
  --output /tmp/traitorsim-day-02-plan.json \
  --force
```

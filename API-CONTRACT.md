# TraitorSim API Contract — World Projection (v1)

Stable HTTP contract for world-state projection, consumed by **TraitorSim3D
(Unreal)** and the web dashboard. This is an additive shim over the existing
engines — it does not replace the report JSON import path or any existing
`/api/games` endpoint.

- **Version:** `v1` (every projection response carries `"schema_version": "v1"`)
- **Schemas:** [`src/traitorsim/events/schemas.py`](src/traitorsim/events/schemas.py) (Pydantic v2)
- **UE polling:** poll the projection endpoint every **1–5 seconds**. Responses
  are small (~1–5 KB for 22 players). There is no push channel in v1; a
  WebSocket feed is a candidate for v2.
- **TraitorSim3D stub path:** point the UE HTTP client at
  `GET {base_url}/api/sessions/{session_id}/projection/world` (production base:
  `https://traitorsim.rbnk.uk`). Local dev base: `http://127.0.0.1:8000` (or
  whatever port uvicorn runs on).

---

## Session IDs

A `session_id` identifies one game run. It equals the **report filename stem**
for completed games (e.g. `game_20260104_012251` for
`data/reports/game_20260104_012251.json`) — the same convention the UI
database uses for `game_id`. Live runs of `GameEngineAsync` generate ids in
the identical `game_YYYYMMDD_HHMMSS` format.

Allowed characters: `[A-Za-z0-9_-]+`. Anything else is a 404.

## Endpoint

```
GET /api/sessions/{session_id}/projection/world
```

| Status | Meaning |
|--------|---------|
| `200`  | `WorldProjection` JSON (below) |
| `404`  | Unknown session (no live snapshot and no report on disk) |
| `503`  | Core `src/traitorsim/events` package not importable in this deployment |

**Resolution order** (server side):

1. **Live snapshot** — `data/sessions/{session_id}/world_snapshot.json`,
   refreshed by the engine on every emitted event. Serves running games and
   is the freshest source.
2. **Completed report** — `{REPORTS_DIR}/{session_id}.json`, mapped to a
   projection on the fly. Serves any historical game.

### Example response

```json
{
  "schema_version": "v1",
  "session_id": "game_20260104_012251",
  "day": 11,
  "phase": "round_table",
  "location_id": "round_table",
  "players": [
    {
      "id": "player_00",
      "display_name": "Rae Sinclair",
      "alive": true,
      "seat_index": 0,
      "role_visible": "traitor"
    },
    {
      "id": "player_01",
      "display_name": "Gemma Ashworth-Clarke",
      "alive": false,
      "seat_index": 1,
      "role_visible": "faithful"
    }
  ],
  "prize_pot": 47280.49,
  "alive_count": 3,
  "ruleset_id": "uk_s3",
  "ruleset_title": "The Traitors UK Series 3",
  "ruleset_currency": "GBP",
  "ruleset_fidelity": "approximate",
  "ruleset_prize_beneficiary": "personal"
}
```

### Field reference — `WorldProjection`

| Field | Type | Notes |
|-------|------|-------|
| `schema_version` | string | Always `"v1"` for this contract |
| `session_id` | string | Echoes the path parameter |
| `day` | int | Game day (1-based) |
| `phase` | string enum | `breakfast` \| `mission` \| `social` \| `round_table` \| `turret` \| `ended` |
| `location_id` | string | Derived from `phase` via the table below |
| `players` | array | One entry per player, stable `seat_index` ordering |
| `prize_pot` | float | Current prize pot |
| `alive_count` | int | Count of players with `alive: true` |
| `ruleset_id` | string \| null | Additive. Active ruleset profile id selected by the game config (default `"uk_s3"`). |
| `ruleset_title` | string \| null | Additive. Human-readable ruleset title, e.g. `"The Traitors UK Series 3"`. |
| `ruleset_currency` | string \| null | Additive. Prize currency of the active ruleset (`GBP`, `EUR`, ...). `prize_pot` is in this currency. |
| `ruleset_fidelity` | `"faithful"` \| `"approximate"` \| null | Additive. Computed fidelity label of the profile (see `docs/rulesets.md`); the gap list stays server-side. |
| `ruleset_prize_beneficiary` | `"personal"` \| `"charity"` \| null | Additive. Who the prize is for. `charity`: the winners play for their chosen charities, so the pot is not personal winnings. |
| `world` | object \| null | Additive. Season staging from the ruleset's world overlay, shared with the GM World Bible: `ruleset_id`, `show_title`, `location_name`, `location_region`, `host`, `rooms[]` (`location_id`, `label`, `layout`, `note`) and `fire` (`layout_id`, `participant_mode`, `site`, `host_position`, `stations`). `fire.stations` is null until the finale starts, then has one `{index, x, y, facing_deg}` per finalist (unit circle, fire at origin, host toward (0, -1)). Never carries roles or twist state. See `docs/world-bible.md`. |

The `ruleset_*` fields are present on live snapshots written by the
current engine. They are `null` for older snapshots and for the
completed-report fallback, so clients must treat them as optional.

### Field reference — player entry

| Field | Type | Notes |
|-------|------|-------|
| `id` | string | Engine player id, e.g. `player_07` |
| `display_name` | string | Persona name |
| `alive` | bool | |
| `seat_index` | int \| null | Stable ordering for seating/placement in UE |
| `role_visible` | string \| null | `"traitor"` \| `"faithful"`. v1 is public: a role is present only after an authoritative public reveal; living and final-firepit-hidden roles remain null. |
| `fire_station_index` | int \| null | Additive. Station in `world.fire.stations` once the finale has started; null otherwise. |

## Phase → location map

Location ids follow the `WORLD_BIBLE.md` *Spatial Graph and Castle Layout*
section. Two ids differ from the original draft table because canon demands
it: the morning gathering room is the **Breakfast Hall** (no "great hall"
exists in canon) and the traitors meet in the **Traitors' Turret** (not a
"tower").

| Phase | `location_id` |
|-------|----------------|
| `breakfast` | `breakfast_hall` |
| `mission` | `castle_grounds` |
| `social` | `drawing_room` |
| `round_table` | `round_table` |
| `turret` | `traitors_turret` |
| `ended` | `round_table` |

Engine-internal phase strings are normalized before they reach clients:
`game_ended` → `ended`, `initialization` → `breakfast`, `roundtable` →
`round_table`. Clients only ever see the six values above.

## Event log (persistence format)

The event sink is **append-only JSONL** (chosen over SQLite to keep the UI
database untouched and the log trivially replayable/tail-able):

```
data/sessions/{session_id}/
├── events.jsonl          # one GameEvent per line, append-only
└── world_snapshot.json   # latest WorldProjection, atomically replaced
```

`GameEvent` line format:

```json
{
  "session_id": "game_20260706_120000",
  "timestamp": "2026-07-06T12:00:01.123456+00:00",
  "type": "phase_changed",
  "day": 3,
  "phase": "turret",
  "payload": {"phase": "turret"}
}
```

Event `type` vocabulary (v1): `session_started`, `day_started`,
`phase_changed`, `player_banished`, `player_murdered`, `vote_completed`,
`game_ended`. The `payload` dict is event-specific and may gain keys without
a version bump; removing or renaming keys requires `v2`.

Events are emitted by `GameEngineAsync` (guarded — event logging can never
alter game outcomes; failures degrade to a warning log). Disable with
`GameConfig(enable_event_log=False)` or inject a custom bus via
`GameEngineAsync(config, event_bus=...)`.

## Versioning

- `v1` is additive-stable: new optional fields and new event types may appear;
  existing fields will not be removed or change meaning.
- Breaking changes bump `schema_version` and will be served alongside `v1`
  during a deprecation window.

## Server configuration

| Env var | Default | Used for |
|---------|---------|----------|
| `REPORTS_DIR` | `/app/reports` | Completed report JSONs (backend convention) |
| `SESSIONS_DIR` | auto-detected `data/sessions` under the project root | Live snapshots + event logs |
| `TRAITORSIM_SESSIONS_DIR` | `<repo>/data/sessions` | Engine-side sink location |

## Private replay and POV projections (v2)

Gate C1 adds v2 capabilities without changing the v1 route or response model:

```
GET /api/sessions/{session_id}/projection/world/v2?mode=public
GET /api/sessions/{session_id}/projection/replay?mode=public&cursor=0&limit=50
```

Modes are `public`, `contestant`, `traitor_team`, and `audience`. Every private
mode requires a real `viewer_id` and `Authorization: Bearer ...`; query-string
tokens are not accepted. Replay cursors are non-negative sequence numbers and
the server returns strictly later events in sequence order. `limit` is 1–100.

Private credentials are configured only through
`TRAITORSIM_PROJECTION_AUTH_FILE`. The referenced regular JSON file must have
exact mode `0600` and this bounded schema:

```json
{
  "schema_version": "v1",
  "credentials": [
    {
      "token_sha256": "<64 lowercase hex characters>",
      "session_id": "game_example",
      "viewer_id": "player_01",
      "modes": ["contestant"]
    }
  ]
}
```

Only SHA-256 token digests are stored. Audience credentials are separate and
may contain only the `audience` mode. Missing, unreadable, malformed, or
insecurely permissioned auth configuration yields `503`; absent Bearer
credentials yield `401`; invalid or incorrectly scoped credentials yield
`403`. Digest comparisons are constant-time.

The engine writes `canonical_replay.v2.jsonl` and
`host_world_snapshot.v2.json` as private `0600` files. Canonical records use
schema `traitorsim.replay.v2`, sequences beginning at 1, deterministic event
IDs, logical day/phase/ordinal, and a SHA-256 chain over sorted compact UTF-8
JSON semantic content. Readers validate the complete chain before projecting
any event. Public `events.jsonl` and `world_snapshot.json` remain v1 and never
contain the private knowledge snapshots or overlays.

Canonical append precedes public append. A public-write failure can therefore
leave a valid canonical-only tail; recovery keeps that tail readable. Every
persisted public event must have earlier canonical backing, but the converse is
not guaranteed, so consumers must not assume bidirectional correspondence.

POV data is generated from the knowledge snapshot attached to each replay
event (or from the separate host snapshot for live world v2), not from final
state. Public mode exposes only explicit public role reveals and public Shield
grants. Contestants see self knowledge and only their own private Seer/Shield
knowledge; a living Traitor also sees the then-living team. `traitor_team`
rejects any viewer who was not then a living Traitor. Audience is separately
authorized and sees allowlisted true-role, Shield, and Seer knowledge. Dagger
is absent for the frozen `uk_s3` contract.

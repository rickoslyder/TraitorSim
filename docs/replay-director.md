# Replay Director core v1

## Scope and security boundary

Pure Python/Pydantic v2 offline compiler and CURRENT-frame projector. No game engine imports, model calls, network, rendering, server, or deployment. The demo is explicitly SYNTHETIC, not a live simulation. The prior three-clip replay adapter is unchanged and its outcome-bearing H3 clips are NOT admitted as atmosphere assets.

Repository: `/home/hermes/work/traitorsim-director-20260905`, existing branch `feature/replay-director-v1`. Browser implementation belongs to another worker and was neither inspected nor changed.

A `DirectorRound` is PRIVATE, including its event log, graph, role roster, outcomes, and coverage metadata. Never serve its dump, event list, graph, checksum, asset identifiers derived from it, or exception text to a browser. Serve only `project_frame` results. The projector recompiles the artifact from its validated events on every request and rejects any noncanonical derived fields. Models forbid extras, use strict types, and are frozen; nested containers can still be mutated, hence recompilation rather than trust in `frozen=True` alone.

## Public Python API

```python
from traitorsim.director import compile_round, project_frame, DirectorRound
from traitorsim.events.schemas import GameEvent

private_round = compile_round(events, session_id="demo", day=None)
# events: list[GameEvent]; day=None selects highest complete day.
frame = project_frame(private_round, "faithful", 50000, viewer_id=None)
public_json = frame.model_dump(mode="json", exclude_none=True)
# model_dump_json() also omits unrevealed optional player/outcome fields by default.
```

Exact signatures:

- `compile_round(events: list[GameEvent], session_id: str, day: int | None = None) -> DirectorRound`
- `project_frame(round: DirectorRound, pov: Literal['faithful','traitor','omniscient'], time_ms: int, viewer_id: str | None = None) -> DirectorFrame`

Import implementation modules from `traitorsim.director.compiler`, `.projection`, `.models`, or use package exports. Invalid input raises `ValueError` (including Pydantic `ValidationError`). Do not send raw validation errors to clients: Pydantic errors can contain private input values. Map to a generic 400/422. Invalid traitor viewer requests must not fall back to another POV.

The future HTTP server must separately authenticate/authorize POV selection and viewer ownership. A known traitor ID is NOT authentication. Protect omniscient access. Do not expose a private artifact/static directory. Cache by authorized POV + viewer + time, never by time alone. Avoid hashes/ETags of private artifacts and log only sanitized errors. Core validation of viewer identity is not a substitute for session authorization.

## Strict input contract

CLI accepts UTF-8 JSONL only, exactly one object per physical line, with no blank lines, malformed lines, duplicate JSON keys, nonfinite JSON constants, or skipped records. One trailing newline is valid. Limits: 10 MiB and 100,000 events. Each envelope requires:

```
{session_id: identifier, timestamp: string, type: existing_event_type,
 day: nonnegative_strict_integer, phase: string, payload: object}
```

Identifiers match `[A-Za-z0-9_-]+`, length 1–128. All events must belong to the requested single session, start with exactly one `session_started`, and have nondecreasing days. Original zero-based line index is preserved as `SESSION:event:000000`; no timestamp sort or filtering. Timestamps are retained privately but never drive replay timing. Existing `GameEvent` is permissive: information already coerced/lost by its constructor cannot be recovered by this API. At a raw HTTP/file boundary use `InputEvent.model_validate` first; the CLI does so before any upstream model coercion. No upstream model was changed.

Supported strict payloads (unlisted fields rejected, not ignored):

- `session_started`: `players: [{id, name, role?}]`, optional `total_players`, `num_traitors` (strict nonnegative counts), `rule_set: string`. Names are 1–80 chars, rendered as text, never HTML. Minimum two roster entries; selected round needs at least three living participants at vote start. Initial roles are exactly `faithful`, `traitor`, or absent/null. Missing roles remain `None`; do not infer them from murder, total traitors, or later reveals. Duplicate IDs and contradictory counts are rejected.
- `day_started`: `{day}` matching envelope.
- `phase_changed`: `{phase}` matching envelope; known phase spellings only. Duplicate same-day phases, including roundtable spelling aliases, are rejected.
- `vote_completed`: `votes: {voter_id: target_id}`, `vote_counts: {target_id: strict_nonnegative_integer}`, optional `revote_triggered: bool`, `random_resolution: bool`, `winner: id`, `tie_resolution` below. All living players must cast one non-self vote. All refs must be living roster members. Tallies must match ballots exactly (explicit zero tallies are permitted). Winner must match the sole maximum or verified explicit tie result.
- `player_banished` / `player_murdered`: `{player_id, player_name?, role?, role_revealed?: bool}`. Name must agree with roster if supplied; role must be valid and not contradict a known initial role. `role_revealed` defaults true for legacy explicit banishment role records. Explicit false suppresses the public role even when the private payload includes it. Murder never implies a publicly known role. Known traitors cannot be murder victims.
- `game_ended`: `{winner: 'faithful'|'traitor', survivors?: [names], prize_pot?: nonnegative finite number}`. Names match the existing emitter contract, not IDs. Supplied survivors must exactly match remaining roster names. Reject winner contradicting known surviving roles and any later events. Unknown roles cannot support full win-condition verification; no game-end narrative is projected.

Vote/banishment envelopes require `round_table` or `roundtable`; murder requires `turret`; end requires `ended` or `game_ended`. Duplicate session/day/vote/banishment/murder/end lifecycle records fail. Vote -> matching banishment -> murder must occur in original order on the selected day. No selected complete day means error, not a partial stub. Earlier eliminations determine alive-at-start; eliminated players cannot vote, be targeted again, or resurrect. The entire supplied log is validated even when selecting an earlier day.

### Explicit ties and unsupported rule variants

An unchanged tied ballot can only be preserved with deliberate explicit resolution data:

```
random_resolution: true,
tie_resolution: {
  method: "random_draw",
  tied_ids: ["b", "c"],
  selected_id: "c"
}
```

The tied set is recomputed from ballots; IDs must be unique and exactly equal that set; selected ID must belong to it and match the subsequent banishment and optional winner. This verifies consistency of a recorded result, not randomness/fairness of the original draw. A bare engine `random_resolution=true` does NOT identify a verified winner and fails closed. No draw is performed. No raw GameEvent enum types are added.

Dagger weights, incomplete revote voter sets, countback evidence, recruitment, failed-murder-only rounds, and other unrecorded mechanics are unsupported: do not guess or fix their logs. Unknown candidate/claim/confidence metadata is rejected. A successful revote is accepted only if its final recorded ballots satisfy this narrow complete-unit-ballot contract.

## Private artifact shape: `director.v1`

`DirectorRound` fields:

- `schema_version`, `private: true`, `session_id`, `day`, `duration_ms: 65000`.
- `events: InputEvent[]`: complete validated original input, PRIVATE.
- `players: PrivatePlayer[]`: roster-order identity fields below plus initial `role: faithful|traitor|null`.
- `alive_at_start: id[]`; `prior_eliminations: Elimination[]`.
- `vote: {ballots, tallies, winner, source_event_id}`.
- `banishment`, `murder`: `{player_id, source_event_id, kind: banished|murdered, revealed_role: role|null}`.
- `beats: [{id, start_ms, end_ms, source_event_ids, depends_on, scene_template, camera, status}]`. IDs form a linear dependency graph; statuses are `authoritative|editorial|unavailable`. Missing deliberation has no fake sources. Turret's murder source belongs to the PRIVATE graph only.
- `coverage_gaps: string[]`: accusations, discussion, candidates, recorded arrival order, editorial layout, and applicable absent role information. Never return this private variable list wholesale in frames.
- `atmosphere: {max_cost_usd: 1.2, slots: AtmosphereSlot[]}` (details below).

All portraits and palette choices depend exclusively on initial roster order: `seat_index` zero-based; `portrait_token: portrait-000`, etc.; palette cycles `slate, ochre, teal, plum, copper, navy`. Identity includes `source_event_id` for the roster and `layout_status: editorial`. These are renderer tokens, not generated image URLs. No hash of role, target, or raw round exists.

## Public frame shape: `director.frame.v1`

Always present:

```
{
 schema_version, session_id, day, duration_ms: 65000, time_ms, pov,
 phase, scene_template, camera, scene_status,
 players: [{id, name, seat_index, palette, portrait_token, source_event_id,
            layout_status: "editorial", state: "alive"|"banished"|"murdered",
            role?, role_source_id?, elimination_source_id?}],
 messages: [string]
}
```

Optional, only when currently disclosed:

- `vote: {ballots: {id:id}, tallies: {id:int}, winner: id, source_event_id}`.
- `banishment: {player_id, source_event_id}`.
- `murder: {player_id, source_event_id}`. Before breakfast this is a locked target for privileged POVs, not a public eliminated state.
- `breakfast: {label, pending_ids: id[], arrived_ids: id[], anonymous_staging_step: int, staging_note: string}`.

Every original roster member remains in `players`; absence from the array is never used to disclose future death. No raw events, future beats/dependencies, private coverage arrays, candidates, confidence, emotions, hidden counts, atmosphere prompts, or artifact digest are included. No private faithful reasoning exists or is fabricated. Prior eliminations remain publicly eliminated throughout later rounds.

## Exact timing and POV policy

Intervals are start-inclusive/end-exclusive, except the final 65000 frame is valid and stable. Values outside 0–65000, booleans, floats, and string times are rejected by the Python API.

| Phase | ms | Scene / camera | Disclosure |
|---|---|---|---|
| orientation | 0–8000 | round_table / overhead | roster and editorial layout |
| deliberation | 8000–20000 | round_table / table_master | `Individual accusations not recorded` |
| vote | 20000–30000 | round_table / slates | complete recorded ballots, tallies, winner at 20000 |
| banishment | 30000–38000 | round_table / portrait | banished state at 30000; explicit permitted role at 34000 |
| turret | 38000–50000 | traitors_turret / empty_master | no fabricated discussion/candidates; privileged target lock at 45000 |
| breakfast | 50000–65000 | breakfast_hall / doorway | public victim reveal at 62000 |

Faithful has no living traitor identities. Omniscient can see explicitly known initial roles from time zero, but outcomes still obey scheduled thresholds. Traitor requires explicit viewer ID, alive at round start, verified initial traitor, and still living at the current slice. A traitor banished at 30000 loses traitor access then. Traitor shows own/team initial roles, never faithful roles except explicit public banishment disclosures. Any supplied unknown viewer is rejected, in every POV. Faithful is a public-information lens, not a player-specific private-knowledge model.

### Breakfast noninterference and deliberate staging trade-off

The exact label is `Editorial arrival staging (order not recorded)`.

At 50000, `pending_ids` contains EVERY pre-murder survivor, in roster order; actual victim state stays alive. Through 61999 it continues to contain every candidate. Anonymous doorway staging steps progress at 50000/54000/58000, without named arrivals, occupancy changes, or victim-dependent counts.

This is deliberate: named victim-excluding arrivals before the reveal necessarily leak information when the victim is changed, even if two candidates remain. To satisfy whole-frame hidden-victim noninterference, v1 postpones named roster-order staging until the public uncertainty-collapse threshold. At 62000 the victim is revealed with the murder source ID and marked murdered. Survivors then arrive progressively in stable roster order excluding the victim, completing by 64000. At 65000 pending is empty and final state stable. This is editorial, NOT reconstructed recorded arrival chronology. Do not interpret anonymous steps as factual arrivals or infer absence before 62000. A selected round with only one pre-murder survivor is rejected rather than revealing the victim through a singleton pending set.

## Atmosphere budget and renderer boundary

Three slots maximum, each exactly 5000 ms, 768P, 16:9, `project: traitorsim`, IDs `atmosphere-1` to `atmosphere-3`, `status: not_rendered`; aggregate cap `max_cost_usd: 1.20`. Prompts describe only empty corridor, stone stairwell, and breakfast hall atmosphere, no people, names, text, roles, outcomes, or state-changing action. No generated asset URL, paid call, spend, or fake completion is recorded. A future shared-renderer adapter may map `duration_ms / 1000` to its seconds parameter and enforce total spend. Slots are compatible descriptors, not proof of rendering. Old outcome-bearing H3 media requires separate review and is not automatically admissible.

## Optional rich input: deferred, not silently invented

No sidecar loader or rich projection is enabled in v1. All raw extras are rejected. A future separately versioned normalized sidecar may define source-linked claims (`id`, `speaker_id`, `target_id`, exact `text`, `source_event_ids`, explicit audience, reveal time) and deliberately provided `arrival_order` with source links. It must validate roster references, source existence and audience, chronology, and privacy before projection. A coarse event reference alone does not prove that a claim occurred. Do not place accusations/discussion into the existing GameEvent enum or assume the deferred contract is currently executable. This packet delivers the complete coarse-log path, not a stub rich pipeline.

## CLI and path safety

Run from a trusted common root; BOTH input and output paths must be within cwd. Parent directories must already exist. Reject `..`, symlinks in any path component, nonregular files, and paths outside cwd. Open via pinned directory descriptors with `O_NOFOLLOW`; outputs use `O_EXCL`, permissions 0600, never overwrite. Existing input/output collisions and hard-link aliases fail. No force flag. A disk error can leave an exclusive partial output; nothing is deleted automatically.

```sh
PYTHONPATH=src python -m traitorsim.director.cli compile \
  --events tests/fixtures/director/synthetic.jsonl --session demo --day 1 \
  --output tests/fixtures/director/my-new-private-round.json
PYTHONPATH=src python -m traitorsim.director.cli frame \
  --input tests/fixtures/director/synthetic.private-round.json \
  --pov faithful --time-ms 65000
```

Compile requires explicit output. Frame writes only public JSON to stdout. Errors exit 2 with a generic sanitized message. `synthetic.private-round.json` was actually compiled in this packet and must not be publicly served. No server is started here.

## RED -> GREEN evidence

Only `tests/test_director_core.py` was run; no old tests/engine/provider plugins. Command:

```
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -p no:cacheprovider tests/test_director_core.py -q
```

Recorded real sequence:

1. RED before implementation: exit 2, 1 collection error in 0.25s, missing `compile_round` import.
2. GREEN first vertical slice: 40 passed in 2.56s.
3. RED added edge cases: 3 failed, 49 passed in 3.76s (single candidate, murder after last verified traitor banishment, wrong event phase).
4. RED omission regression: 1 failed, 53 passed in 3.63s (default serialization retained null role).
5. GREEN: 54 passed in 3.46s.
6. RED duplicate-phase subset: 1 failed, 1 passed, 54 deselected in 0.23s.
7. Final focused GREEN: 56 passed in 3.58s. Black: all six Python files unchanged; Ruff: all checks passed.
8. Real CLI compile wrote the private synthetic fixture. Real CLI faithful final frame returned murdered `d` with `demo:event:000003`, banished `c` with public faithful role, arrivals `[a,b,e,f]`, no living roles, and empty pending IDs.

Tests serialize entire frames at 22 phase/reveal boundaries, all POVs; compare hidden victim variations through faithful 61999 and privileged 44999, living-role variations at every beat, banishment role before 34000, and changed vote/banishment candidates before vote disclosure. Unknown private candidate metadata is rejected rather than admitted and redacted. Additional tests cover determinism, artifact roundtrip/tampering, raw strict JSON types, no overwrite/collision/path bounds, malformed JSONL, missing rounds, mixed sessions, duplicate IDs/lifecycle, unknown/eliminated targets, corrupt/bool/negative counts, valid and unsupported ties, prior-day eliminations, unknown roles, invalid viewers/times, last-traitor and single-candidate fail-closed behavior, winner consistency, honest gap messages, and final source provenance.

No full suite, operability `--apply`, external reviewer, browser tests, or production deployment was run. Those would exceed the explicit write/test boundaries. Independent review is UNAVAILABLE in this packet; focused self-review/static checks are not represented as cross-agent approval.

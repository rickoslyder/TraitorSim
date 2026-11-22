# Opt-in producer capture → Director contract

Status: bounded offline producer integration, default off, not deployed. The accepted contract's four Python modules and documentation remain unchanged. This adapter is not a full-game acceptance, serving/authentication layer, or replacement engine.

## Capture and replay

From `/home/hermes/work/traitorsim-producer-20260922`, with existing project dependencies (including Pydantic v2):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python /home/hermes/work/traitorsim-producer-20260922/scripts/capture_director_producer.py /absolute/path/to/new-directory
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m traitorsim.director_contract.producer_cli /absolute/path/to/new-directory/async-hidden/capture.json --cursor 7
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m traitorsim.director_contract.producer_cli /absolute/path/to/new-directory/async-hidden/capture.json --cursor 8
```

The first replay precedes successful breakfast release; the second shows the murder. `--view player --viewer-id p7` and `--view omniscient` are explicit research lenses, NOT authentication. The adapter CLI is read-only, returns 2 with empty stdout and a fixed generic error on invalid input, and reads at most 2 MiB plus an overflow byte. Do not publish captures, normalized artifacts, provenance, manifests, legacy logs, or snapshots to viewers.

The capture runner requires an absolute NEW directory whose parent exists; it never overwrites a directory/file. It creates a 0700 root and uses exclusive-create 0600 files. Legacy EventBus files are created inside that inaccessible root and set to 0600 before completion. Partial directories remain private if a run fails; do not mistake one without a manifest for successful capture. No automatic persistence exists in the recorder. File paths are host-selected local paths, not a filesystem sandbox.

Each `async-revealed`, `async-hidden`, `containerized-revealed`, and `containerized-hidden` subdirectory contains:

- `capture.json`: original exported private recorder bytes, including original timestamps;
- `contract.json`: deterministic normalized partial-lifecycle authority;
- `provenance.json`: private digest, coverage report, and complete source-boundary mapping;
- `offline/events.jsonl` and `offline/world_snapshot.json`: original real EventBus outputs, explicitly omniscient/private.

The manifest records generator identity, actual methods, scripted inputs, file hashes, and source hashes. Hashes are integrity receipts, not signatures or proof against a host rewriting bytes and hashes together. Independent captures have real, different timestamps. Determinism means compiling the SAME bytes twice yields byte-identical artifact/provenance, not identical clocks across captures.

## Public Python API

```python
from traitorsim.director_contract.producer import Recorder, compile_capture
from traitorsim.director_contract.producer_capture import write_private

recorder = Recorder(session_id="host_session", engine="async")
# Supply director_recorder=recorder alongside a matching normal EventBus
# when constructing an engine in an independently authorized game lifecycle.
# This example intentionally does not construct any provider or run a game.
private_bytes = recorder.export()  # rejects missing bootstrap or sticky failure
compiled = compile_capture(private_bytes)
view = compiled.current_view(cursor=1, view="public")
# Optional explicit host-private persistence only:
write_private("/absolute/new-file.json", private_bytes)
```

`Recorder(session_id, engine)` accepts engine identity `async` or `containerized`. The optional engine constructor keyword `director_recorder` defaults to None. Normal event emitters pass the actual returned GameEvent into `record(event, initial_roles)`; only SESSION_STARTED observes/copies initial role authority. (The copy is an immediate JSON-owned snapshot, not a mutable state reference.) No roles are added to the legacy session payload. `fail()` permanently invalidates export. Missing bus/emission failures invalidate enabled capture, even though legacy emission remains best-effort. Capture exceptions are swallowed without logging their content and do not skip legacy snapshot writes.

`export()` returns immutable bytes and validates the whole prefix every time. `compile_capture(bytes)` is pure, strict, and atomic. `Compilation.artifact` and `.provenance` are PRIVATE bytes. `current_view(cursor, view, viewer_id)` invokes the unchanged contract projector only at complete source boundaries and returns fresh allowlisted knowledge. Source ordinal 0 is the empty prefix. The wrapper uses `director.producer.view.v1` and removes contract `through_seq`: otherwise a private murder would change public bytes through the expansion count. Released fact identifiers remain the contract's opaque sequential IDs. No capture hashes, source ordinal, mapping, or coverage report appears in this view.

The accepted standalone contract CLI still works on `contract.json` using `--through-seq`; its normalized sequences are not producer steps. Use the adapter's source cursor for producer replay. There is no intermediate producer cursor between a successful murder's normalized attempt and resolution.

## Authority and disclosure

Capture schema `director.producer.v1` has exactly schema_version/session_id/engine/records. Each record has a contiguous strict integer ordinal. Event records contain a copied GameEvent, canonical-event SHA-256 and initial_roles (bootstrap only, otherwise null). Announcement records are typed `murder_announced` markers with source_ordinal/player_id/day. Limits: 2 MiB total; 1,000 records; depth 12; 128 object fields; 160-character general strings; 64 players; IDs 1–64 restricted ASCII; player names 1–80. Boolean integers, duplicate JSON keys, unknown fields/kinds, extra authority, missing/duplicate bootstrap, inconsistent identities, source rewrites without matching digest, and invalid marker relationships fail closed with bounded generic diagnostics.

- Session roster joins are public. Every initial role is host-private. Self-role delivery policy is deliberately **none**; no recipient or traitor gets self/teammate truth automatically.
- Banishment records authoritative elimination plus public elimination disclosure. Role disclosure occurs only when the source's strict boolean `role_revealed` is true. The source role must equal copied initial authority; recruitment/other changes cannot be silently backfilled.
- A recorded successful murder expands to one attempt plus one successful resolution at the SAME source boundary. The legacy engine never observed a separate earlier attempt; no timestamps or blocked attempts are fabricated. Both facts remain private until release. Omniscient sees the recorded result immediately.
- Breakfast obtains a token from the exact pending recorded murder BEFORE narration, then emits a marker only AFTER `await gm.announce_murder_async` returns successfully. The token carries the source ordinal and stable player ID, not a name lookup. Duplicate display names do not redirect it. A name consistency check is not identity resolution. No marker on failed narration, absent victim, absent source, same-day/early release, or repeated release. Late successful release is supported. Phase entry alone is never release evidence.
- DAY_STARTED, PHASE_CHANGED, VOTE_COMPLETED and GAME_ENDED are strict metadata-only records with explicit private coverage. GAME_ENDED does not produce a terminal or normalized endgame; the contract's mandatory `unanimous_or_two` declaration is unused by this partial artifact, not a claim of producer rule equivalence.

Unsupported: unsuccessful/blocked attempts, no-murder authority, protections/shields, dagger authority, recruitment, seer disclosures, phase opportunity budgets, ballots as normalized authority, finale/victory/endgame, and role changes. Mechanics absent from the coarse source are not inferred. This recorder is not a completeness oracle for richer mutable GameState mechanics; opt-in users must keep interpretation within this coverage. Unknown source authority fails closed rather than disappearing.

## What the no-model runner actually executes

Both engine objects use `__new__` with explicit GameState/GameConfig: eight fixed players, two traitors, no shields/daggers/death-list/recruitment/seer/voice/dramatic entry. It never invokes `run_game_async`, production main, provider constructors, or a full game. The hidden-role variant sets final_player_count=7 solely to exercise the existing role-reveal predicate; no endgame method runs.

Real methods: `_emit_session_started` (also called by production run_game_async after initialization/start narration), `_emit_event`, `_run_roundtable_phase_async`, `_resolve_vote_tie_async`, `_run_turret_phase_async`, `_run_breakfast_phase_async`, EventBus emit/serialization/snapshot, and GameState mutations. Async engine vote collection and reflection orchestration stay real with ScriptedPlayer objects. Containerized engine vote collection, murder choice, and reflection HTTP boundaries are scripted async functions. GM announcements are labeled fixed successful ScriptedGM responses. Votes deterministically banish p1 (p1 votes p3); murder target is p2. Day explicitly advances from 1 to 2. Global randomness for incidental real containerized shortlist/entry logic is seeded and restored. No ties or unsupported mechanics are selected. No SDK import stubs were required on this host.

Network connect/connect_ex/create_connection/DNS, subprocess construction, GM/backend construction, and HTTP client construction are denied during the harness. Asyncio's local socketpair is left usable. Tests actively probe these guards. This is an accidental-call guard, not an adversarial Python sandbox.

Generated fixtures under `tests/fixtures/director_producer/generated` come from this exact runner, not a shadow engine. Hand-authored corruption cases live in tests and audit test scratch, separately from generated captures.

## Tests and limitations

Run only the two focused files, using a new absolute audit scratch path:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m pytest -q -p no:cacheprovider --basetemp=/absolute/audit/new-test-scratch tests/test_director_producer.py tests/test_director_contract.py
```

Coverage includes both engines and reveal variants; real EventBus round trip; immutable roles and event snapshots; failure latch and continued legacy snapshots; default-off payload/snapshot parity; failed/late/no-source/no-victim breakfast; duplicate names; hidden-role/target public differentials; complete murder expansion boundaries; malformed source/markers; CLI generic diagnostics; manifest hashes; no-clobber and private permissions. No full directory suite or integration_async suite is run. Broad regression and fresh target-host capture belong to parent acceptance.

Pre-existing privacy limitations remain: legacy event logs/world snapshots and the legacy world-projection HTTP API are omniscient, not public feeds; containerized legacy prompts/state and async roundtable reflections can disclose roles outside this renderer boundary (including async role_revealed=false reflection behavior). This slice does not repair those channels or provide viewer authorization. Capture outputs must stay host-private. No deployment, service restart, infrastructure change, package install, network call, commit or push is part of this implementation.

# Replay Director normalized producer/disclosure contract candidate

Status: opt-in `director.contract.v1`, offline conformance candidate. This is NOT a game engine, live adapter, deployed feature, authentication system, recording format already emitted by TraitorSim, or extension of the existing 65-second Director renderer. No clock, show skin, environment, provider or network belongs in the data core.

## Existing producer reality

The inspected `events/schemas.py` vocabulary is coarse. Both engine emitters provide session roster IDs/names, not a complete role roster; coarse vote data; banishment with `role` and `role_revealed`; and murder victim data. They do not currently emit the normalized authority/disclosure graph below. Existing Director models/projection remain unchanged. The season study supplies requirements, not code authority. No roles are recovered from eliminations, names or final state.

## Run locally

From `/home/hermes/work/traitorsim-contract-20260922`:

```sh
PYTHONPATH=src python -m traitorsim.director_contract tests/fixtures/director_contract/delayed.json --through-seq 5 --view public
PYTHONPATH=src python -m traitorsim.director_contract tests/fixtures/director_contract/acceptance.json --through-seq 8 --view player --viewer-id a
PYTHONPATH=src python -m traitorsim.director_contract tests/fixtures/director_contract/endgame.json --through-seq 12 --view omniscient
```

The CLI reads at most 4 MiB plus one overflow-detection byte, validates the whole artifact, and writes one sorted, compact, ASCII-escaped JSON current view to stdout. No output-file option or overwrite. Invalid JSON, duplicate JSON keys, NaN/Infinity, invalid arguments, relationships, viewer, sequence or file access returns status 2, empty stdout, and only `director-contract: invalid input or arguments` on stderr. Standard `--help` is available. Input is a trusted-choice local file path, not a sandbox for hostile filesystem objects.

Python API (Pydantic v2 required; no new dependencies):

```python
from traitorsim.director_contract import (
    Artifact, ContractError, canonical_json, project, validate_artifact,
)
validated = validate_artifact(authority_dict)
view = project(validated, through_seq=5, view="public")
encoded = canonical_json(view)
```

`validate_artifact` and `project` are the semantic boundaries. Calling a Pydantic model constructor alone validates shape, not the complete event graph. Pass a dict or Artifact, not a JSON string. The CLI additionally enforces JSON lexical constraints; duplicate keys cannot be recovered from an already-parsed dict. `canonical_json` is an encoder, not a validator or disclosure boundary: only serialize a projected view for a viewer, never an Artifact.

## Envelope and bounds

Artifact fields, all required:

- `schema_version`: `director.contract.v1`.
- `label`: `synthetic conformance` or `normalized authority`. Every repository fixture is synthetic, never a producer-generated recording.
- `session_id`: identifier.
- `possible_players`: 2–64 unique IDs. This is a private possible roster, NOT actual participation or public identity.
- `endgame_rule`: only `unanimous_or_two` is supported.
- `events`: 0–10,000 events, beginning at sequence 1, contiguous and unique by event ID.

Every event has `event_id`, `session_id`, `sequence`, `kind`, and a kind-specific typed `payload`. IDs are 1–64 ASCII letters/digits/underscore/hyphen; names are 1–80 characters; sequences and interval endpoints are strict integers 1–10,000. Bool is not an integer. Lists of recipients, choices and survivors have explicit bounds. Unknown fields, kinds, duplicate IDs, cross-session events, forward/self links, unknown subjects and malformed audiences fail closed. Nested Python structures are limited to depth 16. Every model uses strict, frozen, extra-forbid, always-revalidate Pydantic configuration.

Neither freezing nor a prior successful validation is trusted. Each API call snapshots model fields (rejecting injected extras), rebuilds nested models, and revalidates the entire log including the future suffix. `model_construct`, `model_copy`, mutable nested lists, and serialized input cannot bypass validation. Invalid input never partially updates accepted state: there is no shared accepted-state cache. In-process callers are not a security sandbox against executable Python subclasses, and concurrent mutation during a call is unsupported.

## Authority vocabulary

All fields below are payload fields. A fact mutates world state or records an authoritative observation; it does NOT deliver knowledge.

| kind | typed payload | semantics |
|---|---|---|
| `join` | `player_id`, `name` | Possible player enters exactly once. Name is not public until released. |
| `role` | `player_id`, `role`: faithful/traitor | One explicit initial role per living, joined player. Optional where no role-dependent mechanic needs it. |
| `banishment` | `player_id` | Eliminate a living banish-eligible player. Contains no role. |
| `recruitment_offer` | `player_id`, `offered_role`: traitor | Offer to an explicitly faithful living target; no role mutation. |
| `recruitment_resolution` | `player_id`, `offer_id`, `decision`: accepted/refused | Earlier matching offer, resolved once; target still living and faithful. |
| `role_change` | `player_id`, `resolution_id`, `role` | Only faithful→traitor, linked to matching accepted resolution, committed once. Acceptance alone does not change role. |
| `night_outcome` | `outcome`: no_murder | Explicit independent fact; never inferred from refusal or absence. |
| `protection` | `player_id`, `action`: murder, `start_seq`, `end_seq` | Scoped grant; inclusive interval; no retroactive start. |
| `restriction` | `player_id`, `action`: vote/banish/murder, `start_seq`, `end_seq` | Per-action temporary ineligibility, inclusive interval. Multiple restrictions combine; no global immunity bit. |
| `murder_attempt` | `player_id` | Target is joined, alive and murder-eligible. No elimination. |
| `murder_resolution` | `player_id`, `attempt_id`, `outcome`: blocked/successful, optional `protection_id` | Matching earlier attempt, resolved once. Block requires an actual same-target protection effective throughout attempt through resolution. Success requires no protection link and no overlapping same-target protection; success explicitly eliminates. |
| `endgame_round` | `choices`: list of `{player_id, choice}`; choice endgame/banish_again | More than two living players; exactly current vote-eligible living participants, once each. Zero eligible voters is unsupported. |
| `endgame_resolution` | optional `round_id`, `outcome`: end/banish_again | Matching pending round; unanimity ends, otherwise continue. Missing round ID means explicit auto-end at exactly two living players. |
| `terminal` | `resolution_id`, `winner`: faithful/traitor, `survivors` | Matches an end resolution and exactly the living set, whose roles must be explicit. Under this declared rule, any surviving traitor means traitor winner. Presentation never creates a terminal event. |
| `disclosure` | `fact_id`, `audience` | Deliver an earlier non-disclosure fact; does not mutate world state. |

Pending endgame rounds allow only disclosures until resolution. Continued banishment requires a banishment before another round; after that reaches two, further mutation requires the explicit auto-end resolution. An end resolution allows only terminal authority or disclosures. After terminal, only disclosures are accepted. Late role reveals reference pre-existing role facts, never final mutable roles.

Protection interval changes during an attempt are deliberately conservative: a block needs full coverage and a success needs no overlap. Partial-coverage mechanics fail closed rather than silently declare success. Protection transfer, consumption and early revocation are unsupported. An expired grant is still a historical known fact, not an active protection.

## Disclosure and current views

An audience is exactly one of:

```json
{"kind":"public"}
{"kind":"recipients","recipient_ids":["a","b"]}
```

Recipients are unique explicitly joined IDs at delivery time, including previously eliminated participants. The producer enumerates actual recipients; neither role, teammate membership nor being the fact's subject grants knowledge automatically. A player viewer must have joined by the requested prefix; an eliminated player may retain knowledge. Public/omniscient prohibit a viewer ID. These are research/presentation lenses, NOT access control. A future serving layer must authenticate and authorize independently.

A disclosure releases the named typed fact, not arbitrary prose, claimed secrets or an invented role. Reference-chain expansion is never automatic: disclosing a blocked result releases its target/outcome, not the hidden protection ID, grant, attempt ID or recipient list. Disclose the protection separately to release its holder/action/interval. A role-change disclosure releases its new role version, not the private offer/resolution chain. Altering a link to another valid fact is a different explicit authority statement; this candidate validates consistency, not authenticity or cryptographic provenance.

The fresh allowlisted view contains:

- `schema_version: director.view.v1`, session ID, caller-requested prefix sequence and lens;
- `players`, sorted by ID, only for joins whose identities are known: name, last-known state, optional last-known role and its released source ID, and currently effective known restrictions;
- `facts`, the knowledge inventory of released facts, sorted by fact-time, deduplicated by stable source ID. This is NOT the raw producer event log or a disclosure-delivery ledger;
- optional `terminal`, only when its fact is known.

Facts may identify a player whose name/join has not been released; that disclosure explicitly releases that ID, not its roster identity. The inventory retains historical versions and expired grants/restrictions. Player summaries use the newest known fact-time role version, so a newly undisclosed conversion does not rewrite an old belief, and redelivery of an older role cannot regress a newer known version. Restriction expiry derives solely from its already-known interval and the requested sequence, not future events.

No raw private event dump, disclosure event IDs, audience/recipient lists, hidden causal links, possible roster, final roles, future event IDs, full-log digest, total/hidden event counts or hidden source strings is emitted. The requested sequence and released fact IDs are explicit public metadata; they are not anonymization against producer IDs that themselves encode information. `facts` may include older disclosed roles by design. Omniscient includes prefix facts but uses the same projection allowlist, not the complete private artifact.

Seeking after a later projection is byte-identical to direct seeking. Caller edits to input/model containers are revalidated; edits to returned views cannot poison another call. Public noninterference applies to valid hidden changes with the same released prefix facts. Invalid suffixes intentionally reject even an earlier requested view because whole-artifact validation is atomic.

## Conformance and limits

Fixtures: `delayed.json`, `refusal.json`, `acceptance.json`, `protection.json`, `late-join.json`, `endgame.json`. `expected.json` contains hand-authored expected public, player and omniscient views at decisive boundaries, factored into literal fact definitions and literal expected source-ID lists. Expected data is not computed by the projector. `invalid.json` and `duplicate-key.json` are intentionally invalid synthetic adversarial inputs containing a private sentinel. There are no transcripts or media.

Run only the focused suite:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m pytest -q -p no:cacheprovider tests/test_director_contract.py
```

Tests exercise all fixture views through both Python and subprocess CLI; historical seek, refusal/acceptance contradictions, unknown/late subjects, invalid recipients, mutation isolation, extra-field/model-construction bypasses, bounded schemas, hidden-field noninterference, protection mismatch/expiry/partial coverage, exact eligible choices, unanimity/continued banishment/auto-two, terminal role non-disclosure, and non-secret errors. Unanimous and successful-murder variants also have explicit synthetic authority assembled in the focused tests.

Deliberate exclusions: normal ballot/readout/tally mechanics; arbitrary attributed claims/prose; multiple sessions per artifact; authentication or signatures; show phases/days/night IDs; offer terms/ultimatums; prize money; shields with transfer/consumption; revival/rejoin; reverse role changes; detailed victory rules beyond the declared fixture rule; streaming append or live adapters. In particular, `night_outcome` records a named no-murder fact but does not correlate a day's opportunity budget or infer a night grouping. Pending offers/attempts/rounds are valid incomplete prefixes and do not fabricate resolution. Unknown mechanics/fields are rejected; add a deliberate versioned typed contract before representing them.

Broad baseline regression and target Python 3.12 validation are deferred to the parent. No full simulation or blanket tests-directory run is appropriate for this packet.

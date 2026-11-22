# Replay Director: read-only HTTP serving and integration admission

## Security model: deliberate public educational demo

This is a read-only tailnet demonstration, NOT an authenticated multiuser game.
Faithful, Traitor and Omniscient are educational lens choices, NOT identity,
authentication, authorization or multiuser secrecy boundaries. Anyone admitted to
this demo may deliberately choose Omniscient and see role spoilers. A traitor
viewer ID validates the requested learning slice, not ownership of an identity.
Use tailnet/firewall/reverse-proxy admission to control access to the entire demo.
Do not use this app to protect secrets from admitted viewers. No CORS is enabled.
The existing player's lens explanation makes this distinction, and every frame's
editorial notes repeats it. This supersedes the future authentication prescription
in the prior core document for this explicitly public-demo deployment only.

No agent, model, engine, provider credentials, renderer or generation endpoint is
part of runtime. No writes happen during app startup. No source/fixture/round/log,
private graph, manifest, hashes, OpenAPI, Swagger, ReDoc or directory browsing
routes exist. Generation credentials must never be mounted into runtime.

## Fixture safety and producer role coverage

This fixture demonstrates renderer/projection contracts, not live-engine
interoperability. The current real engine emits initial roster id/name but no
individual roles (game_engine_async.py and game_engine_containerized.py). The
role-rich synthetic input is intentionally synthetic. A source-linked private-role
input is needed for real traitor POV; without verified roles, keep them unknown
and reject traitor-view requests. Do not guess roles from the aggregate or murder
rules. No new sidecar API is introduced here.

The compiler's validation-only role constraints combine roster and explicit
elimination evidence, including non-public evidence. Murder constrains its victim
to non-traitor privately. The original aggregate must remain satisfiable across
all players, including earlier eliminations, and each murder needs a distinct
possible living attacker with unspent traitor budget. These constraints never
rewrite source events, initial private player roles, or historical public unknowns.
Only recorded public role reveals disclose roles at their projection boundary.

The central scene hides all seating/monograms and the table diagram during turret
for every perspective: Attendance and dialogue not recorded. Other scenes are
captioned State map — not room attendance. Loading/errors clear scene identities;
the full public roster in the viewer selector and the HTTP schema are unchanged.

## Factory and startup

`traitorsim.director.server.create_app(events_path, session_id, day=None,
media_root=None, allowed_hosts=None, fixture_label='')` returns an actual FastAPI
app. Source JSONL is read once and compiled at factory time. All source records
are strict Pydantic InputEvents before the core's compiler sees them. The existing
core projector still recompiles its in-memory artifact for canonical validation
on every projection; source files are never reopened on a frame request. This
intentional core safety policy has not been optimized away.

Any startup error raises only `ValueError('Director startup rejected invalid
configuration or source.')`, never a Pydantic payload or path. Defaults permit
Host 127.0.0.1 and [::1]. Supply exact hosts for other bindings/reverse proxies.
A TrustedHost subclass preserves the exact allowlist policy while fixing the
installed middleware's first-colon IPv6 parsing and rejecting malformed ports
and duplicate Host headers. No wildcard patterns, redirects or DNS lookup.

Limits and filesystem policy:

- Source: 10 MiB, 100,000 physical JSONL records maximum. No empty lines, duplicate
  JSON keys, nonfinite constants, extra input fields, unknown event types or
  permissive upstream event coercions.
- Paths may be absolute or cwd-relative. No `..`, symlinks in any component,
  nonregular files, devices or FIFOs. Pinned directory-FD walks use O_NOFOLLOW and
  O_NONBLOCK; regular files are verified with fstat before bounded reads.
- Static assets: three fixed names in director/web, at most 1 MiB each.
- Media manifest: 64 KiB; exactly three admitted slots and six files, each at most
  32 MiB. Bytes are hash-checked and retained in memory. Replacing a media file
  after startup cannot serve unaudited replacement bytes. Restart to read updates.
- Snapshot memory cost is up to 192 MiB for media plus source/artifact/static
  overhead. Large source logs also incur core per-frame revalidation work; this
  is a small demo, not a high-volume public API. External rate limits are advised.

Existing core admission gates remain intact: one session and exactly one start;
strict lifecycle order; living complete unit voters, non-self votes, membership,
counts and selected banishment consistent; prior eliminations cannot vote or be
murdered; known traitors cannot be murdered; no murder after the last possible
living traitor is removed. Banishment roles cannot contradict authoritative initial
roles. Unknown roles stay null. Unsupported recruitment/endgame event variants,
unverified ties and injected opponent-private fields reject honestly. Explicit
verified random-draw ties remain supported under the prior narrow contract.
Source event IDs are original line-index IDs; arbitrary supplied event_id fields
are rejected, never silently merged or treated as authority.

## HTTP presentation contract

The title is Replay Director; TraitorSim context and the deduplicated synthetic
label remain visible. Native transport precedes the stage in DOM and keyboard
order. The desktop stage is 460px; mobile miniature padding is 260px. Full lens
explanation stays in provenance. Public tallies are explicitly labeled recorded
earlier, and breakfast sets are described as editorial grouping, not chronology.
Browser layout/console admission remains parent-owned.

`/favicon.ico` is one fixed in-memory SVG byte literal, served as `image/svg+xml`
with GET/HEAD, explicitly linked from HTML. It reads no file and admits no path
selector, alias or query. Existing CSP, Host, nosniff and query guards are unchanged.

Only GET `/`, `/index.html`, `/player.js`, `/style.css`, `/favicon.ico`, `/healthz`, `/api/meta`,
`/api/frame` and optionally the six exact `/media/...` routes exist. Static/media
also support HEAD. Byte ranges are single inclusive ranges or suffixes, with
206 Content-Range, Accept-Ranges and correct video/mp4 or image/jpeg MIME types.
Invalid/multiple/unsatisfiable ranges return bounded 416 JSON. No file selector,
redirect or generic static-directory mount exists. Unknown routes are 404; other
methods 405. Health returns only `{status: 'ok'}`.

All responses have Cache-Control:no-store. Errors return only `{code,message}`
with fixed safe text. No validation echoes, hidden target IDs or exception strings.
Strict Host, nosniff, no-referrer, same-origin resource policy and CSP apply.
The CSP permits inline styles for the player's computed seat coordinates, not
inline scripts. No cross-origin CORS headers or external resource permissions.

Frame query requirements:

- `pov` required, exactly faithful / traitor / omniscient.
- `time_ms` required, canonical unsigned decimal integer 0–65000. No signs,
  whitespace, leading zeros (except 0), floats, booleans, scientific notation,
  nonfinite values or oversized values.
- Optional `viewer_id`: 1–128 ASCII alphanumeric/underscore/hyphen characters;
  explicit empty and unknown IDs reject. Traitor requires a known living traitor
  at the requested slice, never silently upgrades/falls back.
- Duplicate/unknown query keys reject. Non-frame routes reject queries. Raw query
  and raw path caps are 1024 bytes. Invalid inputs return bounded 400 or 403.

Metadata has EXACT public keys: title, session_id, duration_ms, fixture_label,
players, beats, media. Players are id/name only; beats are fixed neutral ordinal
labels with id/start_ms/end_ms, never outcome-bearing source lists. Media dumps
explicitly allowlist scene/url/poster_url/start_ms/end_ms/label. No role hints,
private digests, source hashes, model or billing/review data escape metadata.
Fixture labels are operator-authored PUBLIC display text (160 chars maximum), not
an automatic source-path label; never put secrets in this public argument.

Frames implement the original viewer packet schema in full: time_ms,
duration_ms, pov, scene, beat, title, message, players, tally, ballots, target_id,
revealed_role, arrivals, unresolved, gaps, notes, source_event_ids. Scene names
are round-table/turret/breakfast. Stable seats are one-based; identity colors
map the core palette to fixed hex values. Monograms derive only from projected
names. Roles are explicitly null when unknown. The full roster stays present,
including traitors and eliminated players; identity is never removed early.

`adapt_frame` accepts ONLY a DirectorFrame, not the private round. No private
round field supplies live state. Nested objects are explicitly reconstructed
from projected fields; no raw Pydantic round dump/redaction. All text is fixed or
projected public messages/identity. Sources include only projected identity,
role/elimination and visible vote/outcome provenance. No private beat graph.

Recorded selection means vote winner during vote, banished identity during
banishment, murder lock/reveal during turret/breakfast when projected. Old vote
selection does not masquerade as a night target. Public ballots remain inspectable
after their 20000 disclosure. At breakfast an alive player's displayed status
is arrived/unresolved only according to the projected breakfast sets. Murdered
status takes precedence at reveal. Before faithful 62000 no current-round murder
target or murdered status appears. Earlier-round public eliminations stay visible.

## Approved correction: grouped breakfast uncertainty collapse

This section supersedes the prior core document's anonymous-only breakfast
paragraph. Only projection.py and its obsolete core-test expectations changed;
compiler/models/private artifacts are unchanged.

At 50000 every pre-murder player (alive before murder, excluding current banished
and earlier eliminated players) is pending. Build a fixed balanced binary tree
from that roster order; split at floor(length/2) only when BOTH children contain
at least two players. Roles and outcomes never determine split points.
At 54000 and 58000 retain the child containing the victim, if splittable. Everyone
outside the retained group is marked arrived. Two/three-player leaves never split.
At 62000 all survivors are arrived, pending_ids=[victim], and the murder target
and murdered status reveal simultaneously. At 65000 pending is cleared.

Exact label: **Editorial arrival staging (order not recorded)**.
Grouped order is synthesized to demonstrate uncertainty, NOT recorded chronology.
This is deliberate partial disclosure of membership in a group with at least two
candidates, not fabricated historical arrivals. Before 54000 ALL valid victim
worlds are identical. Afterward any two victims in the same retained group yield
exactly identical serialized faithful frames until 62000; different groups may
legitimately differ. Role mutations cannot change grouping or faithful frames at
ANY slice. Pre-vote, role, provenance and metadata gates are not weakened.

For the original demo: 50000 pending a,b,d,e,f; 54000/58000 arrivals a,b and pending
d,e,f; 62000 arrivals a,b,e,f and pending d with murder reveal; 65000 pending [].
Small groups remain unsplit; tests enumerate every candidate for 2,3,4,5,6,22,64
pre-murder candidates (therefore including 2,3,4,5 post-murder survivors), and every known faithful victim in the original roster.
The legacy `anonymous_staging_step` field now denotes scheduled editorial group
steps for API compatibility; it is not a claim about anonymous historical events.

## Admitted atmosphere

No new spend or generation was performed. The existing audited directory is:
`/home/hermes/audit/traitorsim-replay/director-20260905/media`.

The strict manifest requires version=1, kind=editorial-atmosphere,
model=minimax/h3-max/text-to-video, estimated_cost_usd='1.20', billing_verified=false,
source_event_ids=[], duration_ms=15000, bounded review string and three exact slots:

| Scene | mp4 / jpg stem | Window |
|---|---|---|
| round-table | /media/00-round-table | 0–5000 |
| turret | /media/01-turret | 38000–43000 |
| breakfast | /media/02-breakfast | 50000–55000 |

Both served file hashes are checked; source_sha256 is syntax-validated private
provenance for the unavailable pre-label generation original, not falsely claimed
as verified against a served file. No raw manifest route exists. Duplicate keys,
extra/missing fields, conflicting identities, malformed hashes, symlinks, changed
bytes or other windows fail before boot. Hashes prove correspondence to the
operator-admitted manifest, not semantic safety against a malicious operator
replacing BOTH manifest and files. Visual audit is a separate parent-owned gate.
The supplied review explicitly is NOT exhaustive frame-by-frame review.

Every clip/poster bears **AI DRAMATIZATION — NOT GAME FOOTAGE** in the player;
existing clips also have the burned-in warning. Billing is estimated, not verified.
Empty source IDs correctly identify scenery as nonauthoritative. The previous
outcome-bearing replay clips are not admitted. Without --media-root, media=[] and
the player clearly retains the deterministic scene: no fake render completion.
Test-created media bytes only prove hashing/routes/ranges, not playability.

## Commands (parent-owned launch, not run in writer)

From `/home/hermes/work/traitorsim-director-20260905` (or corresponding Aegis copy):

```sh
PYTHONPATH=src python -m traitorsim.director.server \
  --events tests/fixtures/director/synthetic.jsonl --session demo --day 1 \
  --fixture-label 'Synthetic demonstration' \
  --host 127.0.0.1 --port 8796 --allowed-host 127.0.0.1
```

Actual requested Aegis binding / reverse-proxy Host (adjust only transferred media
filesystem root if it differs on Aegis):

```sh
PYTHONPATH=src python -m traitorsim.director.server \
  --events tests/fixtures/director/synthetic.jsonl --session demo --day 1 \
  --media-root /home/hermes/audit/traitorsim-replay/director-20260905/media \
  --fixture-label 'Synthetic demonstration' \
  --host 100.114.189.93 --port 8796 \
  --allowed-host replay-director.ts.rbnk.uk --allowed-host 100.114.189.93 \
  --trusted-proxy 127.0.0.1
```

Only loopback literal or exact IPv4 in 100.64.0.0/10 is accepted by CLI binding.
No localhost DNS, hostname, wildcard, LAN/public addresses or network notation.
Default bind is 127.0.0.1; port 8796. Uvicorn proxy trust is exactly the explicitly
parsed --trusted-proxy IP (default 127.0.0.1), never '*' or environment-derived
trust. Access logging is disabled to avoid query IDs/input echo. Do not bypass
this policy by invoking a separate uvicorn CLI with broader bind/trust settings.
TLS/reverse proxy/firewall/service management are parent's responsibility.

Fixture: session demo, day 1; a=Ada (known traitor for private test configuration),
b=Bo, c=Cy, d=Dee, e=Eli, f=Flo. Public metadata contains no such role annotation.
Banishment c; murder d. Do not publish the private-round fixture. No fixture copy
or recomputation was needed, and neither original fixture was modified.

## Verification ownership

Writer runs only in-process ASGI TestClient and focused core pytest plus existing
Node tests. No server binding, live endpoint, browser launch, network, install or
full-engine suite. Requirements-director.txt is the exact already-installed Python
3.11+ Linux runtime closure, not the AI engine project dependencies. Pytest/httpx
and Playwright are parent/test dependencies and are not runtime requirements.
The installed Starlette emits an httpx TestClient deprecation warning; tests work
without installation, and nothing was upgraded to silence it.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
  python -m pytest -p no:cacheprovider tests/test_director_core.py tests/test_director_server.py -q
node --test tests/test_director_player.mjs
```

Parent browser acceptance, only after serving on Aegis:

```sh
python tests/director_browser_acceptance.py \
  --url https://replay-director.ts.rbnk.uk \
  --output-dir /tmp/director-browser-admission \
  --chromium /usr/bin/google-chrome --traitor-viewer a
```

Alternative executable:
`/home/agent/.cache/ms-playwright/chromium-1228/chrome-linux64/chrome`.
If --chromium is omitted, only those two explicit installed paths are considered;
never Playwright's default install path and never a browser download.

The script writes actual failures, completed check names and screenshot paths to
acceptance.json. It uses native selects/buttons/range mouse+keys and response/DOM
waits, not sleeps as assertions. Exact reveal thresholds, default faithful,
transport/keyboard, provenance/lens clearing, viewer rejection, injected 503,
delayed REAL omniscient response with abort deliberately disabled, media failure,
reduced motion, desktop 1440x1000, phones 390x844/320x740 and landscape 844x390 are
checked. Screenshots cover six main beats and viewport layouts. Network/console
failures are reported, not hidden as browser success. The 503 and media/race
fault injections are explicitly test faults, not claimed server observations.
No role-discovery endpoint is used. --traitor-viewer comes from the parent's local
fixture knowledge. Small-coarse synthetic fixture semantics are expected by the
threshold assertions; arbitrary later-day fixtures need corresponding expectations.
Browser code is delivered and syntax-checked, NOT executed by this packet.

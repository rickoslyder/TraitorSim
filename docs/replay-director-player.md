# Replay Director browser player

## Scope and usage

This is a dependency-free, native HTML/CSS/ES-module presentation client, not the compiler or an HTTP server. The three browser assets are in `src/traitorsim/director/web/`. Serve `index.html`, `player.js` (JavaScript MIME type), and `style.css` together through the parent-owned HTTP adapter, on the same origin as `/api/meta` and `/api/frame`. Opening `index.html` through `file://` is not the supported integration path. No backend was started or verified for this packet.

Run the focused offline suite from the repository root:

```
node --test tests/test_director_player.mjs
node --check src/traitorsim/director/web/player.js
```

Node 22 supports importing this native ES module without adding a package manifest. The tests exercise production helpers, controller promises, abort generations, text-only token rendering with a minimal DOM double, and the actual bounded fetch utility. They are not browser screenshot tests.

## Reading and operating the replay

The default lens is Faithful with optional spectator viewer. The viewer menu lists every metadata player by name only. Traitor requires a known traitor selected by the user; the server may reject it with 400/403. Rejection is deliberately generic and never displays the response body. Omniscient is explicitly marked as role spoilers. These are pedagogical lenses, not authentication identities.

Use Play/Pause, Restart, Previous/Next beat, the native range, or the neutral beat buttons. Previous moves to the nearest strictly earlier beat start; Next moves to the nearest strictly later start, then the endpoint. Space toggles playback only outside native controls, links, editable content and disclosure summaries. No arrow-key interception is installed.

Playback uses `performance.now()` and `requestAnimationFrame`, rather than adding fixed frame increments. It pauses at exactly 65,000 ms. Frame fetching has a 250 ms minimum network-start interval, including manual seeks and the final slice. Slow slices apply backpressure rather than being continually aborted by ordinary playback. Explicit lens changes and seeks abort and synchronously clear all old frame surfaces, including provenance and live-region content, before scheduling a replacement. Generation checks reject late responses and late errors even if abort loses the race. The end clock stops immediately; the final authoritative slice may follow after network/rate-limit latency. Frame timestamp is shown separately from playback position.

Errors clear the frame and pause. Requests time out after ten seconds; Retry fetches the current position. Metadata failure has its own retry. Restart pauses, clears frame/error/media, and requests time zero while retaining the explicitly chosen lens and viewer.

Routine pending refreshes retain the already-authorized frame DOM and same-slot media source, without clearing, reloading or pausing on each poll. The frame may lag the advancing clock; no future state is predicted or prefetched. Non-null frame plus no error—not `loading=false`—is the renderer/media eligibility rule. Explicit invalidation remains the synchronous privacy barrier for seeks, lens/viewer changes, failures, timeouts and disposal; media still obeys its declared half-open windows. The focused DOM/media regression covers deferred success, failure and manual changes. Release r1 remains withdrawn: parent-owned uninterrupted 65-second browser playback on Aegis must still verify bounded per-clip load/emptied counts and no routine polling restarts.

## Evidence and composition

The main deterministic stage uses a circular table, a distinct turret floor, and a warmer breakfast treatment within the same charcoal/slate theme. Seat order is sorted by the supplied stable seat, never by role or status. Eliminated monograms are faded/dashed, but names remain readable. `unresolved` does not imply a victim. On narrow phones, monograms remain in the spatial diagram and the readable seat/name/role roster sits below it within the same stage. No cast photographs or external fonts are used.

Only the current frame provides roles, statuses, tallies, public ballots, selection, arrivals, uncertainty, source IDs, gaps and editorial notes. Unknown roles read “Role hidden.” Arrival lists are sets, not chronology. No accusations, claim edges, dialogue, reaction psychology or future outcomes are synthesized. Timeline buttons intentionally use ordinal beat numbers and timestamps rather than potentially revealing metadata labels. The current beat label and title come from the current frame.

Fixture labeling is persistent. The provenance disclosure explains authoritative/editorial/unavailable coverage and exposes selected source IDs, not a raw payload inspector. All provided display strings use `textContent`; player color is limited to six-digit hex with a muted fallback.

## Optional atmosphere

The client only considers the first three supplied media windows. Each is capped at five seconds and at the replay endpoint; invalid or overlapping windows are ignored. URLs must be root-relative local paths. Media only appears in its own declared scene and half-open time interval. There is no looping. A muted, playsinline video plays only during playback and is synchronized to the window offset. Outside slots the deterministic stage remains, without a poster. Every displayed poster/video has the visible label:

AI DRAMATIZATION — NOT GAME FOOTAGE

Reduced motion uses the canonical static poster, not autoplay video. Missing/failed media or playback rejection quietly retains the deterministic stage and exposes a media status. A four-second readiness deadline prevents an indefinite media wait. Generated media remains non-authoritative decoration.

## Required HTTP adapter assumptions

- Implement the exact packet's `GET /api/meta` and `GET /api/frame?pov=...&time_ms=INTEGER&viewer_id=OPTIONAL` contracts. There are no write calls, raw artifacts, full-round JSON, provider manifests or event-log requests.
- Metadata duration is exactly 65,000 ms. Metadata player names/IDs and beat metadata are public and must not encode hidden roles or future results. `players` must not contain roles.
- Every frame is independently filtered for its requested lens and viewer, including free text, notes, source IDs, ballot arrays, targets, unresolved sets and scene choice. The browser cannot compensate for server-side leaks. A response must echo the requested `pov`.
- Return the entire roster in every frame, retaining stable IDs, seats, identity colors and monograms after elimination. The client does not retain historic player state to fill omissions. Seats must be unique and stable, and the frame arrays/nullable fields must follow the stated contract.
- Ineligible traitor viewers return 400/403 without role hints. Lens selection is not authorization. Use response cache controls that prevent cross-viewer reuse (the client also requests `cache: no-store`).
- Return only canonical safe, locally served room clips/posters, with no private content or redirects to external resources. Declare up to three chronologically ordered non-overlapping five-second windows with correct scene names. Serve usable video MIME types and byte ranges; posters must be images. The adapter owns canonical URL validation beyond the client's local-path restriction.
- Frame time represents the requested authoritative presentation position. The client never predicts missing state or assumes that all state changes have already arrived with its smoothly advancing clock.

## Parent-owned verification

No backend, live endpoint, browser, screenshot, screen-reader or codec integration was exercised in this packet. Aegis should verify 1440px desktop, 390px/320px phones and 844×390 landscape; long names and real roster density; no horizontal overflow; keyboard/focus order; open-provenance clearing during omniscient-to-faithful transitions; rapid scrubs/viewer rejection; network timeouts; actual media seeking, reduced motion and failures. These are integration checks, not claimed completed tests.

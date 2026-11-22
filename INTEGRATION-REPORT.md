# TraitorSim integration report

Local branch only. Nothing was pushed. Production and dockerhost were not modified.

- Worktree: `/home/hermes/work/traitorsim-integration-202611`
- Branch: `integration/2026-11`
- Base: `local/canon-v2` at `159b012f98c042382cd018ec7786665e6b1fc236`
- Code fix: `0290600c42047f16581febacd033597775a0f107`
- Branch tip is the commit that adds this report. Read it with `git rev-parse HEAD` in the worktree.

## Merge commits

| Order | Commit | What landed |
| --- | --- | --- |
| 1 | `3f776d3` merge: origin/main agent operability kit into canon-v2 | Agent operability kit |
| 2 | `a656f50` merge: feature/fish-audio Fish TTS and Rhubarb lip sync | Fish TTS and Rhubarb lip sync |
| 3 | `b342b2f` merge: feature/three-clip-replay into canon-v2 | Three-clip replay, opt-in player backend factory |
| 4 | `ac108fe` merge: feature/concordia-agent-backend-pilot Gemini 3.8 Flash, opt-in | Concordia backend, still opt-in |
| 5 | `51024e3` merge: feature/replay-director-v1 replay director core | Replay director core |
| 6 | `d6d9f09` merge: feature/director-contract-20260922 director contract | Director contract |
| 7 | `c61e436` merge: feature/director-producer-20260922 producer capture | Producer capture hooks |
| 8 | `0290600` fix: adapt stranded capture and fixtures to canon authority | Post-merge fixes; canon guards kept |

Director work was committed locally on `feature/replay-director-v1` before the merge. The producer worktree's uncommitted engine edits were the capture hooks merged in step 7. No remote was updated.

## Conflicts and resolutions

Only the files named below conflicted. No conflict markers remain.

### origin/main — `game_engine_async.py`, `GameRunner.tsx`

- Roster reset: kept the canon initializer. It already clears seer, recruitment, roundtable, and finale contexts plus the GameState fields main was resetting. Main's smaller idempotent clear was not used as a replacement.
- GameRunner: kept both imports. `buildViewer3dUrl` stays, and `CastleBroadcastPanel` stays.

### feature/three-clip-replay — `game_engine_async.py`

- Player agents are `Dict[str, PlayerBackend]`, built with `create_player_backend`.
- `ensure_supported_agent_backend` runs before roster mutation. Unknown backends are rejected first. `claude_sdk` remains the default. Concordia is not imported on that path.
- Ballot path stays canon `vote_with_fallback` with `ballot_context` (`round_id`, `stable_round_id`, `eligible`, `allowed_target_ids`). The three-clip simpler vote block was not taken.

### feature/director-producer-20260922 — `game_engine_async.py`, `game_engine_containerized.py`

- Kept both import sets: canon replay helpers and producer capture helpers.
- Session start is only `self._emit_session_started()`. The inline `SESSION_STARTED` writer was not kept.
- `capture_event` runs only when `emit_once` actually appends. A missing bus calls `capture_failed`.
- Murder narration still happens before the breakfast publication. A failed narration does not publish `player_murdered` and does not write `murder_announced`.
- `GameEngineContainerized` still uses `DisabledLegacyEngineMeta`. The legacy engine was not re-enabled.

Fish, Concordia, replay-director, and director-contract merges did not conflict.

### Post-merge fix (`0290600`)

Canon stayed the mechanics authority. The stranded tests and the producer compiler were adapted around it:

- Concordia and scripted players carry `tool_context`. Vote and murder validation still go through the MCP tools, including `active_ballot_round` and `allowed_murder_target_ids`.
- Containerized emit passes a knowledge snapshot, strips `role` when `role_revealed` is false, and emits a vote payload the canon bus accepts.
- Producer validation accepts canon metadata events and the canon vote-completion keys. Breakfast `player_murdered` is the public reveal. There is no private turret murder log on the async engine, so async does not emit `murder_announced`.
- Visual-plan fixtures write the legacy `events.jsonl` the plan reader consumes. They do not bypass EventBus validation by weakening it.
- `aiohttp`, `pydub`, and `httpx` are declared in `pyproject.toml` because the merged engine imports voice and the containerized client at import time.

## dockerhost

Read-only. `hooks.ts`, `projection.ts`, and `docs/CASTLE-BROADCAST.md` in the dockerhost working tree are byte-identical to this branch. `GameRunner.tsx` and `CastleBroadcastPanel.tsx` differ because this branch also has the viewer3d link and a clipboard/error guard the dockerhost working tree lacks. Those dockerhost bytes were not copied in; doing so would drop the viewer3d link already kept from the origin/main resolution. No dockerhost file was written.

## Tests

Pre-merge pass/fail counts per source branch were not captured in this session. Do not treat the integrated counts as those branches' historical results.

Verified on this worktree after `0290600`, with `PYTHONPATH` unset and `/home/hermes/venvs/traitorsim-integration`:

```
pytest tests -q --tb=line -m "not integration"
930 passed, 2 skipped, 1 deselected
```

- Skipped: `tests/test_concordia_player_backend.py:528` and `:573`. Cause: optional `gdm-concordia` extra is not installed. Concordia stays opt-in; these were not forced green by installing it.
- Deselected: `tests/test_lipsync.py::test_opt_in_real_rhubarb_if_present`. It is marked `integration` and was not run. No live paid LLM game was run.

Frontend, in `traitorsim-ui/frontend`:

- `npm run lint`: pass (eslint, max warnings 0)
- `npm run build`: pass (`tsc && vite build`)
- `npm test -- --run`: 7 files, 64 tests passed

The venv also has `ffmpeg-python` from an earlier collection probe. Nothing in the tree imports it, so it was not added to `pyproject.toml`.

## Unresolved

- The one integration-marked lipsync/rhubarb test was not executed. It is skipped by marker, not failing.
- Two Concordia tests stay skipped until the optional extra is installed. That is intentional.
- Ruff still reports pre-existing style findings on the merged engine and producer files. Ruff was not a requested gate and those findings were not mass-rewritten.
- `GameEngineContainerized` remains unusable as a live engine (`DisabledLegacyEngineMeta`). Producer tests construct it only through the offline harness.
- No push. Production was not touched.

# Worksheet: concordia-player-backend-pilot

## Objective

Implement and independently verify the approved opt-in Concordia player cognition backend while preserving TraitorSim's authoritative rules, default Claude SDK behavior, event/UI contracts, and resource-safety boundaries.

## Scope

- Optional `gdm-concordia==2.4.0` extra for Python 3.12+.
- Lazy Concordia backend construction behind explicit `GameConfig.agent_backend` selection.
- POV-safe observation projection, bounded vote/murder choices, reflection memory, and checkpoint state.
- Existing TraitorSim MCP validators remain the action commit boundary.
- Deterministic offline tests against the real Concordia package.
- No deployment, default switch, full simulation, live model call, UI, Unreal, or GM replacement.

## Assumptions

- The architecture and acceptance criteria in `docs/concordia-player-backend-pilot.md` were approved by Richard's `proceed` instruction.
- Base Python 3.11 must remain usable without Concordia.
- A user-scoped Python 3.12 virtual environment is acceptable for isolated verification.
- The default backend remains `claude_sdk`.

## Planned Files

- `pyproject.toml`
- `src/traitorsim/core/config.py`
- `src/traitorsim/core/game_engine_async.py`
- `src/traitorsim/agents/player_backend.py` or equivalent
- `src/traitorsim/agents/concordia_player_backend.py`
- `tests/test_concordia_player_backend.py`
- `tests/test_integration_async.py` if needed
- `docs/concordia-player-backend-pilot.md`
- `.agent-operability/worksheets/concordia-player-backend-pilot.md`

## Files Touched

- `pyproject.toml`
- `src/traitorsim/core/config.py`
- `src/traitorsim/core/game_engine_async.py`
- `src/traitorsim/agents/player_backend.py`
- `src/traitorsim/agents/concordia_player_backend.py`
- `tests/test_concordia_player_backend.py`
- `docs/concordia-player-backend-pilot.md`
- `.agent-operability/task-queue.json`
- `.agent-operability/worksheets/concordia-player-backend-pilot.md`

## Test Plan

- Record focused RED failures before production implementation.
- Run focused GREEN tests in Python 3.12 with real Concordia and an offline deterministic model.
- Run the complete safe Python suite on the base environment.
- Run available Ruff/Black/mypy checks over changed files.
- Run AOK validation, false-confidence audit, worksheet validation, and end-of-shift validation.
- Inspect final diff and obtain independent review.

## Validation Evidence

- Initial delegated RED: `python3 -m pytest tests/test_concordia_player_backend.py -v` -> 17 failed, 2 skipped because the backend/config/extra did not yet exist.
- Boundary-regression RED after first review: four focused tests failed for unfiltered hidden events, uncaught invalid/no-target murder, and aliased checkpoint state.
- Base Python 3.11: `python -m pytest tests -q` -> 207 passed, 3 skipped.
- Python 3.12 with real `gdm-concordia==2.4.0`: focused backend suite -> 21 passed.
- New backend/test files: Ruff passed, Black passed, isolated mypy passed with `--follow-imports=skip --ignore-missing-imports`.
- Package build: `uv build --out-dir /home/hermes/artifacts/traitorsim-concordia-build` produced sdist and wheel successfully.
- `git diff --check` passed.
- AOK strict validation passed; scoped unit EOS passed. Full EOS remains red only because the pre-existing frontend lint command invokes ESLint 10 without an `eslint.config.*` file.
- Repo-wide Ruff/mypy still report unrelated pre-existing debt in the legacy engine/voice dependency graph; no broad cleanup was attempted.
- No full game simulation, live model call, deployment, or networked runtime test was run.

## Review Findings

- First exact-route Grok 4.6 review returned `PATCH REQUIRED`: invalid murder could abort the season; event actor/narrative could leak hidden Traitor identity; Concordia checkpoints aliased live memory.
- All three findings received focused RED tests and fixes: murder failures return `None`; public events use a minimal allowlist and fields; checkpoint get/set deep-copy state and the real Concordia test proves restoration.
- Exact-route Grok 4.6 re-review returned `APPROVE` with `route_exact=true`, `completed=true`, `failed=false`, and no worktree changes.

## Handoff

- Branch: `feature/concordia-agent-backend-pilot`.
- Worktree: `/home/hermes/work/traitorsim-concordia-pilot`.
- Default remains `claude_sdk`; Concordia is opt-in and Python 3.12+ only.
- No deployment/default switch/full simulation/live model call performed.

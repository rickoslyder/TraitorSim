# Spec: Concordia Player Backend Pilot

## Objective

Add an opt-in Concordia-backed player cognition path to TraitorSim without replacing or weakening the authoritative game engine. TraitorSim continues to own rules, state mutation, validation, events, narration, UI contracts, and human decisions. Concordia supplies player observation, memory, reflection, and bounded choice generation.

Richard approved this bounded pilot after the source-backed architectural assessment on 2026-08-31.

## Assumptions

1. The existing Claude Agent SDK backend remains the default and behavior-compatible.
2. Concordia is optional and requires Python 3.12+, while the base TraitorSim package continues to support Python 3.10+.
3. The pilot uses Concordia's rational entity prefab with the existing Gemini model setting and key; no new provider or credential is introduced.
4. No full multi-agent simulation, deployment, production default change, or external model call is part of routine verification.
5. Player-visible observations must not expose other players' ground-truth roles.

## Tech Stack

- TraitorSim Python package (`requires-python >=3.10`)
- `gdm-concordia==2.4.0` as an optional extra gated to Python 3.12+
- Concordia rational entity prefab, `AssociativeMemoryBank`, `ActionSpec`, and Gemini wrapper
- Existing TraitorSim `GameState`, MCP action validators, and async engine
- pytest, with a deterministic offline Concordia `LanguageModel` fixture

Authoritative upstream contracts:

- https://github.com/google-deepmind/concordia/tree/main/concordia/prefabs/entity
- https://github.com/google-deepmind/concordia/blob/main/concordia/typing/entity.py
- https://github.com/google-deepmind/concordia/blob/main/concordia/language_model/language_model.py

## Commands

```bash
# Existing safe suite (must not start a game)
python -m pytest tests -q

# Concordia pilot in an isolated Python 3.12 environment
uv venv --python 3.12 .venv-concordia
.venv-concordia/bin/python -m pip install -e '.[dev,concordia]'
.venv-concordia/bin/python -m pytest tests/test_concordia_player_backend.py -q

# Container Flask service wiring (offline fakes; no Docker, no model call)
python -m pytest tests/test_agent_service_backends.py -q

# Static checks when installed
python -m ruff check src tests
python -m black --check src tests
```

## Project Structure

- `src/traitorsim/agents/player_backend.py` — backend protocol/factory and default selection
- `src/traitorsim/agents/concordia_player_backend.py` — optional Concordia adapter
- `src/traitorsim/agents/agent_service.py` — container Flask player service (generic PlayerBackend)
- `src/traitorsim/core/config.py` — opt-in backend configuration
- `src/traitorsim/core/game_engine_async.py` — factory-based player construction only
- `Dockerfile.agent` — Concordia extra only via explicit build arg
- `docker-compose.agents.yml` — secret-safe opt-in env/build args; default remains claude_sdk
- `tests/test_concordia_player_backend.py` — deterministic real-library contract tests
- `tests/test_agent_service_backends.py` — Flask-client backend selection tests (fakes, offline)
- `tests/test_integration_async.py` — default-backend regression

Exact filenames may be simplified if the same boundaries and acceptance criteria are preserved.

## Code Style

```python
class PlayerBackend(Protocol):
    player: Player

    async def cast_vote_async(self) -> str:
        ...
```

Use explicit types, lazy optional imports, dependency injection for offline tests, and post-generation validation before returning any action to the engine.

## Testing Strategy

Implement each behavior with RED -> GREEN evidence:

1. Default configuration still builds `PlayerAgentSDK` agents.
2. Unknown backend names fail before player initialization mutates authoritative game state.
3. Concordia is imported lazily and missing/incompatible runtimes fail with an actionable error.
4. A real Concordia entity driven by a deterministic fake model receives a POV-safe observation and returns only an allowed vote target.
5. Invalid entity output is rejected before reaching game state or MCP action context.
6. Murder selection is limited to alive Faithful targets and passes through the existing validator.
7. Reflection updates Concordia memory without mutating authoritative game state.
8. Concordia entity checkpoint state round-trips.

## Boundaries

### Always

- Keep `claude_sdk` as the default.
- Treat Concordia/model output as untrusted.
- Validate vote and murder targets through existing TraitorSim boundaries.
- Keep game-state mutation inside the engine/current action validators.
- Keep tests offline and deterministic.

### Ask first

- Production deployment or default-backend change.
- Full game execution.
- Adding a new external model provider or credential.
- Changing UI/Unreal event contracts.

### Never

- Use Concordia's LLM Game Master, `EventResolution`, or LLM-managed `WorldState` as authoritative state.
- Expose all player roles to a Faithful observation.
- Start direct multi-agent execution from tests.
- Print or persist credentials.

## Success Criteria

- `GameConfig().agent_backend == "claude_sdk"` and existing default agent creation remains unchanged.
- `GameConfig(agent_backend="concordia")` creates the optional backend only on a supported runtime with the extra installed.
- Real `gdm-concordia==2.4.0` offline tests prove observation, bounded vote, bounded murder, reflection/memory, and state restoration.
- Flask player service defaults to `claude_sdk`, reports `backend` on `/health` and `/initialize`, and serves vote/murder/reflect for a Concordia-shaped backend that has no `tool_context`.
- Concordia/invalid backend initialization fails closed with actionable 500 JSON and does not leave a partial global agent.
- Base Python 3.11 safe suite passes without Concordia installed.
- No deployment, external model call, or full simulation occurs as part of this slice.

## Open Questions

- Behavioral-quality, cost, and latency comparisons require a separately approved live shadow-run after this offline integration slice.
- Suspicion-score updates remain on the current authoritative path; this pilot does not invent a Concordia-to-trust-matrix mutation policy.

## Container player-service slice

The production-shaped Flask player service in `src/traitorsim/agents/agent_service.py` now constructs agents through `create_player_backend`. Default remains `claude_sdk`. Concordia is opt-in per process via environment variables; it is not the image or compose default.

A full 24-agent run, production deployment, or default-backend switch is still not authorized.

### Opt-in variables

Build (Dockerfile.agent; default image does not install Concordia):

- `INSTALL_CONCORDIA` build arg, default `false`. Only `true` or `1` installs Concordia.
- `CONCORDIA_VERSION` build arg, default `2.4.0`.
- Compose passes these as `TRAITORSIM_INSTALL_CONCORDIA` (default `false`) and `TRAITORSIM_CONCORDIA_VERSION` (default `2.4.0`).

Runtime (compose `x-agent-environment`; secrets via host env, never hardcoded):

- `TRAITORSIM_AGENT_BACKEND` — default `claude_sdk`; set `concordia` to opt in
- `GEMINI_API_KEY` — existing Gemini key; passed as `${GEMINI_API_KEY:-}`
- `TRAITORSIM_GEMINI_MODEL` — optional override of `GameConfig.gemini_model`; default `gemini-3.8-flash`
- Existing agent provider settings: `TRAITORSIM_AGENT_PROVIDER`, `TRAITORSIM_AGENT_MODEL`, `TRAITORSIM_AGENT_FALLBACK`, `ZAI_API_KEY`
- Existing Claude credentials: `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`

Do not publish host ports. Agent healthchecks stay on container-local `:5000`.

### Bounded process-level live shadow (at most one model decision)

Not authorized: `docker compose -f docker-compose.agents.yml up`, `./run.sh`, `python -m src.traitorsim`, production deploy, or any 24-agent run.

Authorized only as a separately requested one-process shadow. Python 3.12+, extra installed, key already in the environment. Do not print, log, or paste secrets.

```bash
# Terminal A: one Flask process, Concordia backend, loopback only.
TRAITORSIM_AGENT_BACKEND=concordia PORT=5000 \
  python -c 'from src.traitorsim.agents.agent_service import app; app.run(host="127.0.0.1", port=5000, debug=False)'
```

```bash
# Terminal B: initialize, then exactly one vote. Inspect JSON for backend=concordia
# and a legal target_player_id. Confirm the response body contains no API keys.
curl -sS http://127.0.0.1:5000/health
curl -sS -X POST http://127.0.0.1:5000/initialize \
  -H 'Content-Type: application/json' \
  -d '{"player":{"id":"player_00","name":"Alice","role":"faithful","alive":true,"personality":{},"stats":{}}}'
curl -sS -X POST http://127.0.0.1:5000/vote \
  -H 'Content-Type: application/json' \
  -d '{"game_state":{"day":1,"phase":"round_table","prize_pot":0,"players":[{"id":"player_00","name":"Alice","role":"faithful","alive":true,"personality":{},"stats":{}},{"id":"player_01","name":"Bob","role":"faithful","alive":true,"personality":{},"stats":{}}],"trust_matrix":true,"murdered_players":[],"banished_players":[],"last_murder_victim":null}}'
```

Acceptance: `/health` and `/initialize` report `backend: concordia`; the single `/vote` returns HTTP 200 and a `target_player_id` of `player_01`; JSON has no credential fields. Then stop the process. Do not call `/vote` again and do not start other agents.

Optional one-image rebuild (still not a 24-agent run, still no host ports):

```bash
docker build -f Dockerfile.agent --build-arg INSTALL_CONCORDIA=true -t traitorsim-agent:concordia-optin .
```

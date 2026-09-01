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

# Static checks when installed
python -m ruff check src tests
python -m black --check src tests
```

## Project Structure

- `src/traitorsim/agents/player_backend.py` — backend protocol/factory and default selection
- `src/traitorsim/agents/concordia_player_backend.py` — optional Concordia adapter
- `src/traitorsim/core/config.py` — opt-in backend configuration
- `src/traitorsim/core/game_engine_async.py` — factory-based player construction only
- `tests/test_concordia_player_backend.py` — deterministic real-library contract tests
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
- Base Python 3.11 safe suite passes without Concordia installed.
- No deployment, external model call, or full simulation occurs.

## Open Questions

- Behavioral-quality, cost, and latency comparisons require a separately approved live shadow-run after this offline integration slice.
- Suspicion-score updates remain on the current authoritative path; this pilot does not invent a Concordia-to-trust-matrix mutation policy.

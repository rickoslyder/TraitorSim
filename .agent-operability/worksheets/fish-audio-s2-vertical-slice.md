# Worksheet: fish-audio-s2-vertical-slice

## Objective

Add Fish Audio S2.1 Pro as a selectable, non-authoritative TTS provider for a deterministic Round Table replay/demo slice while preserving existing ElevenLabs behavior and public imports.

## Scope

- Provider-neutral synthesis result and asset boundary.
- Fish REST adapter, validated content-addressed WAV cache, and classified failures.
- Deterministic three-line Round Table CLI and offline tests.
- Operator documentation and explicit privacy/credential gates.
- No default Episode/HITL wiring, deployment, live provider call, or multi-agent simulation.

## Assumptions

- Live synthesis requires `FISH_API_KEY` and consented Fish voice reference IDs.
- No credential is currently available, so live Fish traffic is deferred rather than faked.
- Fish audio remains presentation-only and cannot affect game state.
- WAV is the only admitted format in this slice because RIFF metadata gives an independently checkable duration.

## Files Touched

- `src/traitorsim/voice/tts_boundary.py`
- `src/traitorsim/voice/wav_utils.py`
- `src/traitorsim/voice/fish_audio_client.py`
- `src/traitorsim/voice/fish_roundtable_demo.py`
- `src/traitorsim/voice/__init__.py`
- `tests/test_fish_audio.py`
- `docs/VOICE_MODULE.md`
- `docs/VOICE_CLIENTS_COMPARISON.md`
- `.agent-operability/worksheets/fish-audio-s2-vertical-slice.md`

## Test Plan

- Exercise request shape, headers, emotion-tag preservation, cache identity, WAV validation/duration, error taxonomy, secret non-disclosure, and CLI fail-closed behavior with an injected fake transport.
- Run the focused Fish suite.
- Run the complete safe Python suite; do not start the multi-agent simulation.
- Run Ruff and Black checks over changed Python files.
- Exercise the real CLI in explicit dry-run mode and verify it writes a marked manifest with three segments and no WAV files.

## Validation Evidence

- `python -m pytest tests/test_fish_audio.py -q` — **35 passed**.
- `python -m pytest tests -q` — **162 passed**; existing deprecation warnings and post-suite asyncio subprocess finalizer noise remain unrelated to this change.
- `python -m ruff check ...` — **all checks passed**.
- `python -m black --check ...` — **all changed Python files formatted**.
- Dry-run CLI receipt — `dry_run=True`, `segments=3`, `wav_count=0`, provider `fish-audio`.
- Missing-key path — exits non-zero before creating output artifacts.

## Review Findings

- Removed CLI `--api-key`; credentials are environment-only so they do not leak through argv/process listings.
- Restricted output to WAV until non-WAV duration validation exists.
- Added validation for empty text/voice IDs, invalid latency/sample rate, quota markers on 403 responses, and manifest path traversal.
- Removed a vacuous secret-hiding assertion.
- Corrected privacy wording: Fish's public free-tier processing terms are not clear enough for sensitive inputs, so sensitive traffic is prohibited unless clarified.

## Handoff

Implementation and offline evidence are complete on branch `feature/fish-audio`. A real WAV has not been generated because `FISH_API_KEY` and consented Fish reference IDs are absent. Do not deploy or route private/Meta/gbrain content through the free tier. The next gated step is credential provisioning plus one harmless fixed-text smoke generation.

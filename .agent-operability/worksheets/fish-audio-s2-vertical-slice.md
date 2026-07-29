# Worksheet: fish-audio-s2-vertical-slice

## Objective

Add Fish Audio S2.1 Pro as a selectable, non-authoritative TTS provider for a deterministic Round Table replay/demo slice while preserving existing ElevenLabs behavior and public imports.

## Scope

- Provider-neutral synthesis result and asset boundary.
- Fish REST adapter, validated content-addressed WAV cache, and classified failures.
- Deterministic three-line Round Table CLI, offline tests, and credential-gated live smoke.
- Operator documentation and explicit privacy/credential gates.
- No default Episode/HITL wiring, deployment, or multi-agent simulation.

## Assumptions

- Live synthesis uses the Hermes-vault `FISH_API_KEY`; the secret is injected only into the child process environment.
- The smoke uses Fish's documented public "Energetic Male" reference ID, not private voice material.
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
- Live Round Table smoke — three PCM S16LE mono WAVs at 44.1 kHz; durations 3.669 s, 3.158 s, and 3.762 s; first-pass end-to-end latencies 1.409 s, 1.019 s, and 1.177 s; second pass produced three cache hits.
- Live Fish WAVs use streaming sentinel RIFF/data lengths; both Python and TypeScript parsers now derive the terminal data length from bytes received, backed by regression tests and `ffprobe` evidence.

## Review Findings

- Removed CLI `--api-key`; credentials are environment-only so they do not leak through argv/process listings.
- Restricted output to WAV until non-WAV duration validation exists.
- Added validation for empty text/voice IDs, invalid latency/sample rate, quota markers on 403 responses, and manifest path traversal.
- Removed a vacuous secret-hiding assertion.
- Corrected privacy wording: Fish's public free-tier processing terms are not clear enough for sensitive inputs, so sensitive traffic is prohibited unless clarified.

## Handoff

Implementation, offline tests, and a harmless fixed-text live smoke are complete on branch `feature/fish-audio`. Evidence is under `output/fish-audio-live-20260729/`; no deployment or default Episode/HITL wiring was performed. Do not route private/Meta/gbrain content through the free tier. The next product slice is distinct voice assignment plus program-bus/lip-sync integration.

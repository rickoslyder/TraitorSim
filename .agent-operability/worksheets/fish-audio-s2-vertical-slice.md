# Worksheet: fish-audio-s2-vertical-slice

## Objective

Add Fish Audio S2.1 Pro as a selectable, non-authoritative TTS provider for a deterministic Round Table replay/demo slice while preserving existing ElevenLabs behavior and public imports. Extend with provider-neutral post-TTS lip-sync alignment (Rhubarb) over rendered WAVs for UE-consumable sidecars.

## Scope

- Provider-neutral synthesis result and asset boundary.
- Fish REST adapter, validated content-addressed WAV cache, and classified failures.
- Deterministic three-line Round Table CLI, offline tests, and credential-gated live smoke.
- Provider-neutral Rhubarb lip-sync postprocessor (normalize streaming-sentinel WAVs, memfd dialog, validated sidecar).
- Optional demo CLI wiring (`--lipsync`, `--rhubarb-bin` / `RHUBARB_BIN`, timeout, language).
- Committed technical-evaluation-only public voice registry (no production defaults).
- Operator documentation and explicit privacy/credential gates.
- No default Episode/HITL wiring, deployment, multi-agent simulation, or Unreal project edits.

## Assumptions

- Live synthesis uses the Hermes-vault `FISH_API_KEY`; the secret is injected only into the child process environment.
- The smoke uses Fish public evaluation reference IDs recorded in `fish_eval_voices.json` with explicit non-consent flags — not private voice material and not production defaults.
- Fish audio remains presentation-only and cannot affect game state.
- WAV is the only admitted format in this slice because RIFF metadata gives an independently checkable duration.
- Lip-sync is audio-aligned postprocessing; Fish does not supply timestamps. `timing_provenance=audio_aligned` on sidecars only.

## Files Touched

- `src/traitorsim/voice/tts_boundary.py`
- `src/traitorsim/voice/wav_utils.py`
- `src/traitorsim/voice/fish_audio_client.py`
- `src/traitorsim/voice/fish_roundtable_demo.py`
- `src/traitorsim/voice/lipsync.py` (new)
- `src/traitorsim/voice/fish_eval_voices.json` (new)
- `src/traitorsim/voice/__init__.py`
- `tests/test_fish_audio.py`
- `tests/test_lipsync.py` (new)
- `docs/VOICE_MODULE.md`
- `docs/VOICE_CLIENTS_COMPARISON.md`
- `.agent-operability/worksheets/fish-audio-s2-vertical-slice.md`

## Test Plan

- Exercise request shape, headers, emotion-tag preservation, cache identity, WAV validation/duration, error taxonomy, secret non-disclosure, and CLI fail-closed behavior with an injected fake transport.
- Lip-sync: streaming-header normalization, source preserved, memfd dialog (no plaintext in argv/sidecar/errors), malformed/overlap rejection, path confinement, optional CLI wiring, dry-run truthfulness, fake Rhubarb fixture only in unit suite.
- Run the focused Fish + lipsync suites.
- Run the complete safe Python suite; do not start the multi-agent simulation.
- Run Ruff and Black checks over changed Python files.
- Exercise the real CLI in explicit dry-run mode and verify it writes a marked manifest with three segments and no WAV files; dry-run+`--lipsync` writes no fake sidecar.

## Validation Evidence

- `python -m pytest tests/test_fish_audio.py -q` — **36 passed**.
- `python -m pytest tests/test_lipsync.py -q` — **25 passed, 1 skipped** without `RHUBARB_BIN`; the opt-in real-binary test also passes when Rhubarb 1.14.0 is provided.
- Complete `tests` suite with `RHUBARB_BIN` — **189 passed**.
- Dry-run CLI receipt — `dry_run=True`, `segments=3`, `wav_count=0`, provider `fish-audio`.
- Missing-key path — exits non-zero before creating output artifacts.
- Live Round Table smoke — three PCM S16LE mono WAVs at 44.1 kHz; durations 3.669 s, 3.158 s, and 3.762 s; first-pass end-to-end latencies 1.409 s, 1.019 s, and 1.177 s; second pass produced three cache hits.
- Live Fish WAVs use streaming sentinel RIFF/data lengths; both Python and TypeScript parsers now derive the terminal data length from bytes received, backed by regression tests and `ffprobe` evidence.
- Integrated distinct-cast Fish→Rhubarb CLI smoke — three different public evaluation voices produced 4.644 s, 4.087 s, and 4.226 s WAVs; Rhubarb 1.14.0 emitted 35, 28, and 19 validated A–H/X cues respectively. The manifest and sidecars use portable relative paths and carry hashes; rerun synthesis was three cache hits.
- Downstream UE 5.8.1 proof on TraitorSim3D — the official MetaHuman Animator Speech2Face pipeline imported all three normalized WAVs and produced 3 `SoundWave`, 3 `MetaHumanPerformance`, and 3 mouth-only/head-disabled facial `AnimSequence` assets under `/Game/TraitorSim/Generated/FishAudio/DistinctCast20260729`. A separate editor run verified the receipt, manifest hash, asset classes, and positive animation timing. A second importer run returned verified idempotent success and all nine `.uasset` hashes remained unchanged.

## Review Findings

- Removed CLI `--api-key`; credentials are environment-only so they do not leak through argv/process listings.
- Restricted output to WAV until non-WAV duration validation exists.
- Added validation for empty text/voice IDs, invalid latency/sample rate, quota markers on 403 responses, and manifest path traversal.
- Removed a vacuous secret-hiding assertion.
- Corrected privacy wording: Fish's public free-tier processing terms are not clear enough for sensitive inputs, so sensitive traffic is prohibited unless clarified.
- Lip-sync dialogue boundary uses Linux memfd + `pass_fds` (fail closed off Linux); no durable dialog plaintext; sidecar is text-hash only.
- Rhubarb binary path is explicit/`RHUBARB_BIN` only — never a hardcoded machine cache path.

## Handoff

Implementation, offline tests, the harmless fixed-text live smoke, the integrated distinct-cast Fish→Rhubarb smoke, and downstream UE 5.8.1 MetaHuman asset generation are complete on branch `feature/fish-audio`. Evidence is under `output/fish-audio-live-20260729/` and `output/fish-audio-distinct-cast-20260729/`; no deployment or default Episode/HITL wiring was performed. Do not route private/Meta/gbrain content through the free tier. Lip-sync postprocessing is optional on the demo CLI; portable A–H/X sidecars are generated. In TraitorSim3D, the official MetaHuman Animator audio solver—not invented Rhubarb-to-curve mappings—created three verified facial AnimSequences. Sequencer/runtime playback and visual animation-quality review remain downstream work. The public evaluation voice entries are not production defaults and commercial/likeness rights remain unconfirmed.

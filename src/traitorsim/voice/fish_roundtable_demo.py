"""Credential-gated Round Table demo using Fish Audio S2.1 Pro.

Synthesizes a small deterministic three-line Round Table scene via Fish TTS.
Does not start the multi-agent simulation. Does not touch core game logic.

Usage:
    python -m src.traitorsim.voice.fish_roundtable_demo \\
        --voice narrator=ref_narrator \\
        --voice alice=ref_alice \\
        --voice bob=ref_bob \\
        --out-dir ./fish-roundtable-out

Optional post-TTS lip-sync (provider-neutral Rhubarb alignment over rendered WAVs):
    ... --lipsync --rhubarb-bin /path/to/rhubarb
    # or export RHUBARB_BIN=/path/to/rhubarb

Without FISH_API_KEY (and without --dry-run): fails closed with a
clear setup message and writes no output artifacts.

Privacy: free tier has no DPA; do not send secrets, private correspondence,
Meta material, or gbrain content.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .fish_audio_client import (
    FISH_API_KEY_ENV,
    FISH_AUDIO_DEFAULT_MODEL,
    FISH_AUDIO_PROVIDER,
    FishAudioClient,
)
from .lipsync import LipSyncError, RhubarbAligner, resolve_rhubarb_bin
from .models import DialogueSegment, SegmentType
from .tts_boundary import VoiceAdapterError

DEMO_SCENE_TITLE = "roundtable-demo-v1"
DEFAULT_LIPSYNC_TIMEOUT_S = 120.0
RHUBARB_BIN_ENV = "RHUBARB_BIN"


def build_demo_segments(voice_map: Mapping[str, str]) -> List[DialogueSegment]:
    """Build a deterministic three-line Round Table scene.

    Speakers: narrator, alice, bob. Voice IDs come from ``voice_map``
    (Fish reference IDs). Emotion tags use existing DialogueSegment formatting.
    """
    required = ("narrator", "alice", "bob")
    missing = [s for s in required if s not in voice_map]
    if missing:
        raise ValueError(
            "Missing voice mapping for: "
            + ", ".join(missing)
            + ". Pass --voice speaker=reference_id for each."
        )

    return [
        DialogueSegment(
            speaker_id="narrator",
            voice_id=voice_map["narrator"],
            text="The round table falls silent as the first accusation lands.",
            emotion_tags=["dramatic"],
            segment_type=SegmentType.NARRATION,
            phase="roundtable",
            day=1,
            source_event_index=0,
        ),
        DialogueSegment(
            speaker_id="alice",
            voice_id=voice_map["alice"],
            text="I've been watching Bob all day. Something doesn't add up.",
            emotion_tags=["suspicious", "confident"],
            segment_type=SegmentType.DIALOGUE,
            phase="roundtable",
            day=1,
            source_event_index=1,
        ),
        DialogueSegment(
            speaker_id="bob",
            voice_id=voice_map["bob"],
            text="Me? That's ridiculous. Alice is deflecting.",
            emotion_tags=["defensive", "indignant"],
            segment_type=SegmentType.DIALOGUE,
            phase="roundtable",
            day=1,
            source_event_index=2,
        ),
    ]


def parse_voice_args(values: Sequence[str]) -> Dict[str, str]:
    """Parse repeated ``speaker=reference_id`` arguments."""
    mapping: Dict[str, str] = {}
    for raw in values:
        if "=" not in raw:
            raise ValueError(
                f"Invalid --voice value {raw!r}; expected speaker=reference_id"
            )
        speaker, _, ref = raw.partition("=")
        speaker = speaker.strip()
        ref = ref.strip()
        if not speaker or not ref:
            raise ValueError(
                f"Invalid --voice value {raw!r}; expected speaker=reference_id"
            )
        mapping[speaker] = ref
    return mapping


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def apply_lipsync_to_manifest_entry(
    entry: Dict[str, Any],
    *,
    dialogue: str,
    language: str,
    aligner: RhubarbAligner,
    out_dir: Path,
) -> Dict[str, Any]:
    """Align one synthesized segment and attach secret-free lipsync descriptors.

    Uses the original untagged public dialogue text (not emotion-tagged synth text).
    """
    path = entry.get("path")
    if not path:
        raise LipSyncError("cannot align segment without an audio path")
    sidecar = aligner.align(
        audio_path=path,
        dialogue=dialogue,
        language=language,
        speaker_id=str(entry.get("speaker_id") or "unknown"),
        source_index=int(entry.get("source_index") or 0),
        out_dir=out_dir,
    )
    updated = dict(entry)
    manifest_root = out_dir.resolve().parent
    updated["lipsync"] = {
        "aligned": True,
        "timing_provenance": sidecar.timing_provenance,
        "path_base": "manifest_dir",
        "sidecar_path": Path(
            os.path.relpath(sidecar.sidecar_path, manifest_root)
        ).as_posix(),
        "sidecar_sha256": hashlib.sha256(
            Path(sidecar.sidecar_path).read_bytes()
        ).hexdigest(),
        "normalized_audio_path": Path(
            os.path.relpath(sidecar.normalized_audio_path, manifest_root)
        ).as_posix(),
        "normalized_audio_sha256": sidecar.normalized_audio_sha256,
        "normalized_audio_duration_ms": sidecar.normalized_audio_duration_ms,
        "aligner": {
            "name": sidecar.aligner_name,
            "version": sidecar.aligner_version,
            "recognizer": sidecar.recognizer,
        },
        "text_sha256": sidecar.text_sha256,
        "cue_count": len(sidecar.mouth_cues),
    }
    return updated


def synthesize_scene(
    client: FishAudioClient,
    segments: Sequence[DialogueSegment],
    *,
    lipsync_aligner: Optional[RhubarbAligner] = None,
    lipsync_out_dir: Optional[Path] = None,
    lipsync_language: str = "en",
) -> Dict[str, Any]:
    """Synthesize all segments and build a JSON-safe manifest/receipt."""
    entries: List[Dict[str, Any]] = []
    for index, segment in enumerate(segments):
        tagged = segment.to_tagged_text()
        result = client.synthesize(tagged, segment.voice_id)
        asset = result.asset
        entry: Dict[str, Any] = {
            "source_index": (
                segment.source_event_index
                if segment.source_event_index is not None
                else index
            ),
            "speaker_id": segment.speaker_id,
            "text_hash": text_hash(tagged),
            "text_preview": tagged[:80],
            "emotion_tags": list(segment.emotion_tags),
            "provider": asset.provider,
            "model": asset.model,
            "voice_id": asset.voice_id,
            "sha256": asset.sha256,
            "path": asset.path,
            "byte_length": asset.byte_length,
            "duration_s": asset.duration_s,
            "duration_ms": asset.duration_ms,
            "cache_hit": asset.cache_hit,
            "latency_ms": asset.latency_ms,
            "timing_provenance": asset.timing_provenance.value,
            "word_timings": [w.to_dict() for w in result.word_timings],
            "is_dry_run": result.is_dry_run,
        }
        if lipsync_aligner is not None and not result.is_dry_run:
            if lipsync_out_dir is None:
                raise LipSyncError("lipsync_out_dir is required when aligner is set")
            # Align from original untagged public segment.text — not tagged synth text.
            entry = apply_lipsync_to_manifest_entry(
                entry,
                dialogue=segment.text,
                language=lipsync_language,
                aligner=lipsync_aligner,
                out_dir=lipsync_out_dir,
            )
        entries.append(entry)

    manifest: Dict[str, Any] = {
        "title": DEMO_SCENE_TITLE,
        "provider": FISH_AUDIO_PROVIDER,
        "model": client.model,
        "dry_run": client.dry_run,
        "segment_count": len(entries),
        "segments": entries,
    }
    if lipsync_aligner is not None:
        manifest["lipsync_enabled"] = True
        manifest["lipsync_language"] = lipsync_language
    return manifest


def _missing_key_message() -> str:
    return (
        "Fish Round Table demo: FISH_API_KEY is not set. "
        "Failing closed — no audio or manifest written.\n"
        "Setup:\n"
        f"  1. Export {FISH_API_KEY_ENV}=<your Fish API token>\n"
        "  2. Obtain consented Fish voice reference IDs for each speaker\n"
        "  3. Re-run with --voice speaker=reference_id (repeated) and --out-dir\n"
        "Or pass --dry-run to exercise CLI parsing without network/audio.\n"
        "Privacy: free tier has no DPA; do not send secrets, private "
        "correspondence, Meta material, or gbrain content."
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.traitorsim.voice.fish_roundtable_demo",
        description=(
            "Synthesize a deterministic three-line Round Table scene via "
            "Fish Audio S2.1 Pro (credential-gated)."
        ),
    )
    parser.add_argument(
        "--voice",
        action="append",
        default=[],
        metavar="speaker=reference_id",
        help="Map a demo speaker to a Fish reference_id (repeatable). "
        "Required speakers: narrator, alice, bob.",
    )
    parser.add_argument(
        "--out-dir",
        type=str,
        default=None,
        help="Output directory for WAV assets and manifest.json",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=FISH_AUDIO_DEFAULT_MODEL,
        help=f"Fish model id (default: {FISH_AUDIO_DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--latency",
        type=str,
        default="balanced",
        choices=("low", "balanced", "normal"),
        help="Fish latency mode (default: balanced)",
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Explicit dry-run: no network, no real WAV assets. Manifest marked dry_run.",
    )
    parser.add_argument(
        "--manifest-name",
        type=str,
        default="manifest.json",
        help="Manifest filename inside out-dir (default: manifest.json)",
    )
    parser.add_argument(
        "--lipsync",
        action="store_true",
        help=(
            "After successful WAV render, run provider-neutral Rhubarb lip-sync "
            "alignment and emit UE sidecars. Requires --rhubarb-bin or "
            f"{RHUBARB_BIN_ENV}. Dry-run never claims alignment."
        ),
    )
    parser.add_argument(
        "--rhubarb-bin",
        type=str,
        default=None,
        help=(
            "Path to the Rhubarb Lip Sync executable. Overrides "
            f"{RHUBARB_BIN_ENV}. Never hardcode a machine cache path."
        ),
    )
    parser.add_argument(
        "--lipsync-timeout-s",
        type=float,
        default=DEFAULT_LIPSYNC_TIMEOUT_S,
        help=f"Bounded Rhubarb timeout seconds (default: {DEFAULT_LIPSYNC_TIMEOUT_S})",
    )
    parser.add_argument(
        "--lipsync-language",
        type=str,
        default="en",
        help="Dialogue language for Rhubarb recognizer selection (default: en)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    # Environment-only at the CLI boundary: argv is visible in shell history
    # and process listings, so accepting a bearer token there would leak it.
    api_key = os.environ.get(FISH_API_KEY_ENV)
    api_key = (api_key or "").strip() or None

    if not api_key and not args.dry_run:
        print(_missing_key_message(), file=sys.stderr)
        return 2

    if not args.out_dir:
        print("error: --out-dir is required", file=sys.stderr)
        return 2

    if args.lipsync_timeout_s <= 0:
        print("error: --lipsync-timeout-s must be positive", file=sys.stderr)
        return 2

    try:
        voice_map = parse_voice_args(args.voice)
        segments = build_demo_segments(voice_map)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir).resolve()

    if Path(args.manifest_name).name != args.manifest_name:
        print("error: --manifest-name must be a filename, not a path", file=sys.stderr)
        return 2

    rhubarb_bin = resolve_rhubarb_bin(args.rhubarb_bin)
    if args.lipsync and not args.dry_run and not rhubarb_bin:
        print(
            "error: --lipsync requires --rhubarb-bin or "
            f"{RHUBARB_BIN_ENV} (failing closed; no alignment claimed)",
            file=sys.stderr,
        )
        return 2

    # Fail closed before creating artifacts when not dry-run and no key
    # (already checked). For dry-run we still write a marked manifest only.
    if args.dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        # Build a dry-run manifest without calling real synth paths that write WAV.
        entries = []
        for index, segment in enumerate(segments):
            tagged = segment.to_tagged_text()
            entry = {
                "source_index": (
                    segment.source_event_index
                    if segment.source_event_index is not None
                    else index
                ),
                "speaker_id": segment.speaker_id,
                "text_hash": text_hash(tagged),
                "text_preview": tagged[:80],
                "emotion_tags": list(segment.emotion_tags),
                "provider": FISH_AUDIO_PROVIDER,
                "model": args.model,
                "voice_id": segment.voice_id,
                "sha256": None,
                "path": None,
                "byte_length": 0,
                "duration_s": 0.0,
                "duration_ms": 0,
                "cache_hit": False,
                "latency_ms": None,
                "timing_provenance": "estimated",
                "word_timings": [],
                "is_dry_run": True,
            }
            if args.lipsync:
                # Truthful: dry-run never claims alignment and writes no sidecar.
                entry["lipsync"] = {
                    "aligned": False,
                    "status": "skipped_dry_run",
                    "sidecar_path": None,
                    "normalized_audio_path": None,
                }
            entries.append(entry)
        manifest: Dict[str, Any] = {
            "title": DEMO_SCENE_TITLE,
            "provider": FISH_AUDIO_PROVIDER,
            "model": args.model,
            "dry_run": True,
            "segment_count": len(entries),
            "segments": entries,
            "note": "DRY-RUN: no Fish API call; no real WAV assets produced.",
        }
        if args.lipsync:
            manifest["lipsync_enabled"] = False
            manifest["lipsync_status"] = "skipped_dry_run"
            manifest["note"] = (
                "DRY-RUN: no Fish API call; no real WAV assets produced; "
                "lip-sync not run (no fake sidecar)."
            )
        manifest_path = out_dir / args.manifest_name
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps(manifest, indent=2, sort_keys=True))
        print(
            f"\n[DRY-RUN] Wrote marked manifest only (no WAV): {manifest_path}",
            file=sys.stderr,
        )
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    lipsync_aligner: Optional[RhubarbAligner] = None
    lipsync_dir: Optional[Path] = None
    if args.lipsync:
        assert rhubarb_bin is not None
        lipsync_dir = out_dir / "lipsync"
        lipsync_dir.mkdir(parents=True, exist_ok=True)
        lipsync_aligner = RhubarbAligner(
            executable=rhubarb_bin,
            timeout_s=float(args.lipsync_timeout_s),
        )

    try:
        client = FishAudioClient(
            api_key=api_key,
            out_dir=out_dir,
            model=args.model,
            latency=args.latency,
            dry_run=False,
        )
        manifest = synthesize_scene(
            client,
            segments,
            lipsync_aligner=lipsync_aligner,
            lipsync_out_dir=lipsync_dir,
            lipsync_language=str(args.lipsync_language or "en"),
        )
    except VoiceAdapterError as exc:
        # Ensure no partial secret leakage; message is already scrubbed.
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except LipSyncError as exc:
        print(f"error: lipsync failed: {exc}", file=sys.stderr)
        return 1

    # Safety: never serialize api key into manifest
    dumped = json.dumps(manifest, indent=2, sort_keys=True)
    if api_key and api_key in dumped:
        print(
            "error: refused to write manifest that would contain the API key",
            file=sys.stderr,
        )
        return 1

    manifest_path = out_dir / args.manifest_name
    manifest_path.write_text(dumped + "\n", encoding="utf-8")
    print(dumped)
    print(f"\nWrote manifest: {manifest_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

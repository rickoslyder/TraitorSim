"""Tests for provider-neutral post-TTS lip-sync alignment (Rhubarb).

Fake Rhubarb executable only for unit/adversarial cases. No network.
Optional real-binary smoke is opt-in and skipped when RHUBARB_BIN is unset
or the binary is missing.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import textwrap
from pathlib import Path
from typing import Any, Dict, List

import pytest

from traitorsim.voice.fish_roundtable_demo import main as demo_main
from traitorsim.voice.tts_boundary import TimingProvenance, sha256_hex
from traitorsim.voice.wav_utils import build_silent_wav, parse_wav

# Module under test — import will fail until implemented (RED).
from traitorsim.voice.lipsync import (  # noqa: E402
    ALIGNER_NAME,
    DURATION_TOLERANCE_MS,
    LIPSYNC_SCHEMA_VERSION,
    PRESTON_BLAIR_ALIASES,
    RHUBARB_MOUTH_VALUES,
    LipSyncError,
    LipSyncSidecar,
    MouthCue,
    RhubarbAligner,
    load_fish_eval_voices,
    normalize_wav_for_alignment,
    validate_rhubarb_output,
)

SECRET_DIALOGUE = "SECRET_DIALOGUE_MUST_NOT_LEAK_xyzzy"


def _write_executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _fake_rhubarb(
    tmp_path: Path,
    *,
    cues: List[Dict[str, Any]] | None = None,
    duration: float = 0.5,
    capture_argv_path: Path | None = None,
    exit_code: int = 0,
    stdout: str = "",
    stderr: str = "",
    write_invalid_json: bool = False,
    omit_output: bool = False,
) -> Path:
    """Create a fake rhubarb that honors --output and records argv."""
    if cues is None:
        cues = [
            {"start": 0.0, "end": 0.2, "value": "X"},
            {"start": 0.2, "end": 0.5, "value": "A"},
        ]
    payload = {
        "metadata": {
            "soundFile": "in.wav",
            "duration": duration,
        },
        "mouthCues": cues,
    }
    capture = capture_argv_path or (tmp_path / "fake_rhubarb_argv.json")
    script = tmp_path / "fake_rhubarb.py"
    body = textwrap.dedent(f"""\
        #!{sys.executable}
        import json, sys
        from pathlib import Path

        argv = list(sys.argv)
        Path({str(capture)!r}).write_text(json.dumps(argv), encoding="utf-8")
        out = None
        i = 1
        while i < len(argv):
            if argv[i] in ("--output", "-o") and i + 1 < len(argv):
                out = argv[i + 1]
                i += 2
                continue
            i += 1
        if {omit_output!r}:
            sys.stdout.write({stdout!r})
            sys.stderr.write({stderr!r})
            sys.exit({exit_code})
        if out is None:
            sys.stderr.write("missing --output\\n")
            sys.exit(2)
        if {write_invalid_json!r}:
            Path(out).write_text("not-json", encoding="utf-8")
        else:
            Path(out).write_text(
                json.dumps({payload!r}),
                encoding="utf-8",
            )
        sys.stdout.write({stdout!r})
        sys.stderr.write({stderr!r})
        sys.exit({exit_code})
        """)
    return _write_executable(script, body)


def _streaming_sentinel_wav(
    duration_ms: float = 500.0, sample_rate: int = 44100
) -> bytes:
    wav = bytearray(build_silent_wav(duration_ms=duration_ms, sample_rate=sample_rate))
    # Observed Fish S2.1 Pro streaming sentinel sizes.
    wav[4:8] = (0xFFFFFF24).to_bytes(4, "little")
    wav[40:44] = (0xFFFFFF00).to_bytes(4, "little")
    return bytes(wav)


class TestSchemaAndMapping:
    def test_schema_version_and_timing_provenance(self):
        assert LIPSYNC_SCHEMA_VERSION
        assert TimingProvenance.AUDIO_ALIGNED.value == "audio_aligned"
        assert set(RHUBARB_MOUTH_VALUES) == set("ABCDEFGHX")
        assert set(PRESTON_BLAIR_ALIASES) == set("ABCDEFGHX")

    def test_mouth_cue_and_sidecar_to_dict_secret_free(self, tmp_path: Path):
        cue = MouthCue(start_ms=0, end_ms=100, value="A")
        assert cue.preston_blair == PRESTON_BLAIR_ALIASES["A"]
        sidecar = LipSyncSidecar(
            schema_version=LIPSYNC_SCHEMA_VERSION,
            source_index=0,
            speaker_id="alice",
            language="en",
            source_audio_path="src.wav",
            source_audio_sha256="a" * 64,
            source_audio_duration_ms=500,
            normalized_audio_path="norm.wav",
            normalized_audio_sha256="b" * 64,
            normalized_audio_duration_ms=500,
            aligner_name=ALIGNER_NAME,
            aligner_version="1.14.0",
            recognizer="pocketSphinx",
            text_sha256=hashlib.sha256(b"hi").hexdigest(),
            mouth_cues=[cue],
        )
        d = sidecar.to_dict()
        assert d["timing_provenance"] == "audio_aligned"
        assert d["schema_version"] == LIPSYNC_SCHEMA_VERSION
        assert "text" not in d
        assert "dialogue" not in d
        assert SECRET_DIALOGUE not in json.dumps(d)
        assert d["mouth_cues"][0]["value"] == "A"
        assert d["mouth_cues"][0]["preston_blair"] == PRESTON_BLAIR_ALIASES["A"]
        assert d["mouth_cues"][0]["start_ms"] == 0
        assert d["mouth_cues"][0]["end_ms"] == 100


class TestNormalizeWav:
    def test_repairs_streaming_sentinel_preserves_source(self, tmp_path: Path):
        src = tmp_path / "fish_raw.wav"
        original = _streaming_sentinel_wav(duration_ms=500)
        src.write_bytes(original)
        out = tmp_path / "norm.wav"
        result = normalize_wav_for_alignment(src, out)
        # Source untouched.
        assert src.read_bytes() == original
        norm_bytes = out.read_bytes()
        assert norm_bytes != original
        info = parse_wav(norm_bytes)
        assert info.sample_rate == 44100
        assert info.channels == 1
        assert info.bits_per_sample == 16
        # Ordinary declared lengths (not streaming sentinels).
        assert int.from_bytes(norm_bytes[4:8], "little") == len(norm_bytes) - 8
        assert int.from_bytes(norm_bytes[40:44], "little") == info.data_byte_length
        assert abs(info.duration_ms - 500) < 1.0
        assert result.sha256 == sha256_hex(norm_bytes)
        assert abs(result.duration_ms - 500) < 1.0
        assert result.path == str(out.resolve())

    def test_ordinary_valid_wav_works(self, tmp_path: Path):
        src = tmp_path / "ok.wav"
        src.write_bytes(build_silent_wav(duration_ms=250, sample_rate=44100))
        out = tmp_path / "norm.wav"
        result = normalize_wav_for_alignment(src, out)
        info = parse_wav(out.read_bytes())
        assert info.sample_rate == 44100
        assert info.channels == 1
        assert abs(info.duration_ms - 250) < 1.0
        assert result.duration_ms == int(round(info.duration_ms))

    def test_rejects_malformed_and_non_pcm(self, tmp_path: Path):
        bad = tmp_path / "bad.wav"
        bad.write_bytes(b"not a wav file!!!!!!!!!!!!!!")
        with pytest.raises(LipSyncError):
            normalize_wav_for_alignment(bad, tmp_path / "out.wav")

        truncated = tmp_path / "trunc.wav"
        truncated.write_bytes(build_silent_wav(duration_ms=100)[:20])
        with pytest.raises(LipSyncError):
            normalize_wav_for_alignment(truncated, tmp_path / "out2.wav")


class TestValidateRhubarbOutput:
    def test_accepts_valid_cues(self):
        payload = {
            "metadata": {"duration": 0.5},
            "mouthCues": [
                {"start": 0.0, "end": 0.2, "value": "X"},
                {"start": 0.2, "end": 0.5, "value": "B"},
            ],
        }
        cues = validate_rhubarb_output(payload, audio_duration_ms=500)
        assert len(cues) == 2
        assert cues[0].value == "X"
        assert cues[0].start_ms == 0
        assert cues[1].end_ms == 500

    def test_rejects_unknown_shape(self):
        payload = {
            "metadata": {"duration": 0.5},
            "mouthCues": [{"start": 0.0, "end": 0.5, "value": "Z"}],
        }
        with pytest.raises(LipSyncError):
            validate_rhubarb_output(payload, audio_duration_ms=500)

    def test_rejects_overlap_and_unordered(self):
        overlap = {
            "metadata": {"duration": 0.5},
            "mouthCues": [
                {"start": 0.0, "end": 0.3, "value": "A"},
                {"start": 0.2, "end": 0.5, "value": "B"},
            ],
        }
        with pytest.raises(LipSyncError):
            validate_rhubarb_output(overlap, audio_duration_ms=500)

        unordered = {
            "metadata": {"duration": 0.5},
            "mouthCues": [
                {"start": 0.3, "end": 0.5, "value": "A"},
                {"start": 0.0, "end": 0.2, "value": "B"},
            ],
        }
        with pytest.raises(LipSyncError):
            validate_rhubarb_output(unordered, audio_duration_ms=500)

    def test_rejects_empty_cues_for_speech_duration(self):
        payload = {"metadata": {"duration": 0.5}, "mouthCues": []}
        with pytest.raises(LipSyncError):
            validate_rhubarb_output(payload, audio_duration_ms=500)

    def test_rejects_duration_mismatch(self):
        payload = {
            "metadata": {"duration": 9.0},
            "mouthCues": [{"start": 0.0, "end": 0.5, "value": "A"}],
        }
        with pytest.raises(LipSyncError):
            validate_rhubarb_output(payload, audio_duration_ms=500)

    def test_rejects_final_cue_beyond_tolerance(self):
        # Final end far past audio duration.
        payload = {
            "metadata": {"duration": 0.5},
            "mouthCues": [{"start": 0.0, "end": 2.0, "value": "A"}],
        }
        with pytest.raises(LipSyncError):
            validate_rhubarb_output(payload, audio_duration_ms=500)

    def test_rejects_final_cue_ending_far_before_audio(self):
        payload = {
            "metadata": {"duration": 0.5},
            "mouthCues": [{"start": 0.0, "end": 0.2, "value": "A"}],
        }
        with pytest.raises(LipSyncError):
            validate_rhubarb_output(payload, audio_duration_ms=500)

    def test_duration_tolerance_constant_documented(self):
        assert DURATION_TOLERANCE_MS >= 25


class TestRhubarbAligner:
    def test_align_writes_normalized_and_sidecar(self, tmp_path: Path):
        audio = tmp_path / "src.wav"
        audio.write_bytes(_streaming_sentinel_wav(duration_ms=500))
        capture = tmp_path / "argv.json"
        fake = _fake_rhubarb(tmp_path, duration=0.5, capture_argv_path=capture)
        out_dir = tmp_path / "out"
        aligner = RhubarbAligner(executable=fake, timeout_s=10.0)
        sidecar = aligner.align(
            audio_path=audio,
            dialogue=SECRET_DIALOGUE,
            language="en",
            speaker_id="alice",
            source_index=1,
            out_dir=out_dir,
        )
        assert isinstance(sidecar, LipSyncSidecar)
        assert sidecar.speaker_id == "alice"
        assert sidecar.source_index == 1
        assert sidecar.timing_provenance == "audio_aligned"
        assert (
            sidecar.text_sha256
            == hashlib.sha256(SECRET_DIALOGUE.encode("utf-8")).hexdigest()
        )
        # Files exist under out_dir and are confined.
        norm_path = Path(sidecar.normalized_audio_path)
        side_path = Path(sidecar.sidecar_path)
        assert norm_path.is_file()
        assert side_path.is_file()
        assert (
            out_dir.resolve() in norm_path.resolve().parents
            or norm_path.parent == out_dir.resolve()
        )
        assert (
            out_dir.resolve() in side_path.resolve().parents
            or side_path.parent == out_dir.resolve()
        )
        # Source preserved (streaming header intact).
        assert audio.read_bytes() == _streaming_sentinel_wav(duration_ms=500)
        dumped = side_path.read_text(encoding="utf-8")
        assert SECRET_DIALOGUE not in dumped
        data = json.loads(dumped)
        assert data["timing_provenance"] == "audio_aligned"
        assert "mouth_cues" in data
        assert data["mouth_cues"]
        assert data["path_base"] == "sidecar_dir"
        assert not Path(data["source_audio"]["path"]).is_absolute()
        assert not Path(data["normalized_audio"]["path"]).is_absolute()
        assert (
            side_path.parent / data["source_audio"]["path"]
        ).resolve() == audio.resolve()
        assert (
            side_path.parent / data["normalized_audio"]["path"]
        ).resolve() == norm_path.resolve()

    def test_no_plaintext_dialogue_in_argv(self, tmp_path: Path):
        audio = tmp_path / "src.wav"
        audio.write_bytes(build_silent_wav(duration_ms=500))
        capture = tmp_path / "argv.json"
        fake = _fake_rhubarb(tmp_path, duration=0.5, capture_argv_path=capture)
        aligner = RhubarbAligner(executable=fake, timeout_s=10.0)
        aligner.align(
            audio_path=audio,
            dialogue=SECRET_DIALOGUE,
            language="en",
            speaker_id="bob",
            source_index=0,
            out_dir=tmp_path / "out",
        )
        argv = json.loads(capture.read_text(encoding="utf-8"))
        joined = " ".join(argv)
        assert SECRET_DIALOGUE not in joined
        # Dialog path should be memfd-style, not a durable file containing text.
        assert "--dialogFile" in argv or "-d" in argv
        assert "--extendedShapes" in argv
        assert argv[argv.index("--extendedShapes") + 1] == "GHX"
        # No durable dialog file left under out_dir or tmp with secret.
        for p in (tmp_path).rglob("*"):
            if p.is_file() and p.suffix in {".txt", ".dialog", ".tmp"}:
                content = p.read_text(encoding="utf-8", errors="replace")
                assert SECRET_DIALOGUE not in content

    def test_error_messages_omit_dialogue(self, tmp_path: Path):
        audio = tmp_path / "src.wav"
        audio.write_bytes(build_silent_wav(duration_ms=500))
        fake = _fake_rhubarb(tmp_path, exit_code=1, stderr="boom", omit_output=True)
        aligner = RhubarbAligner(executable=fake, timeout_s=10.0)
        with pytest.raises(LipSyncError) as ei:
            aligner.align(
                audio_path=audio,
                dialogue=SECRET_DIALOGUE,
                language="en",
                speaker_id="n",
                source_index=0,
                out_dir=tmp_path / "out",
            )
        assert SECRET_DIALOGUE not in str(ei.value)
        assert SECRET_DIALOGUE not in repr(ei.value)

    def test_rejects_malformed_rhubarb_json_no_sidecar(self, tmp_path: Path):
        audio = tmp_path / "src.wav"
        audio.write_bytes(build_silent_wav(duration_ms=500))
        fake = _fake_rhubarb(tmp_path, write_invalid_json=True, duration=0.5)
        out_dir = tmp_path / "out"
        aligner = RhubarbAligner(executable=fake, timeout_s=10.0)
        with pytest.raises(LipSyncError):
            aligner.align(
                audio_path=audio,
                dialogue="hello world",
                language="en",
                speaker_id="n",
                source_index=0,
                out_dir=out_dir,
            )
        # No published sidecar JSON (temp leftovers without final name ok).
        published = [
            p
            for p in out_dir.rglob("*.json")
            if p.is_file() and "lipsync" in p.name.lower()
        ]
        assert published == []

    def test_rejects_overlap_from_aligner_no_sidecar(self, tmp_path: Path):
        audio = tmp_path / "src.wav"
        audio.write_bytes(build_silent_wav(duration_ms=500))
        fake = _fake_rhubarb(
            tmp_path,
            duration=0.5,
            cues=[
                {"start": 0.0, "end": 0.4, "value": "A"},
                {"start": 0.3, "end": 0.5, "value": "B"},
            ],
        )
        out_dir = tmp_path / "out"
        aligner = RhubarbAligner(executable=fake, timeout_s=10.0)
        with pytest.raises(LipSyncError):
            aligner.align(
                audio_path=audio,
                dialogue="hello",
                language="en",
                speaker_id="n",
                source_index=0,
                out_dir=out_dir,
            )
        published = [
            p
            for p in out_dir.rglob("*.json")
            if p.is_file() and "lipsync" in p.name.lower()
        ]
        assert published == []

    def test_path_traversal_confinement(self, tmp_path: Path):
        audio = tmp_path / "src.wav"
        audio.write_bytes(build_silent_wav(duration_ms=500))
        fake = _fake_rhubarb(tmp_path, duration=0.5)
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        aligner = RhubarbAligner(executable=fake, timeout_s=10.0)
        # speaker_id / indices must not escape out_dir.
        sidecar = aligner.align(
            audio_path=audio,
            dialogue="hello",
            language="en",
            speaker_id="../escape",
            source_index=0,
            out_dir=out_dir,
        )
        norm = Path(sidecar.normalized_audio_path).resolve()
        side = Path(sidecar.sidecar_path).resolve()
        assert str(norm).startswith(str(out_dir.resolve()))
        assert str(side).startswith(str(out_dir.resolve()))
        assert not (tmp_path / "escape").exists()

    def test_missing_executable_fail_closed(self, tmp_path: Path):
        audio = tmp_path / "src.wav"
        audio.write_bytes(build_silent_wav(duration_ms=100))
        aligner = RhubarbAligner(executable=tmp_path / "no-such-rhubarb", timeout_s=5.0)
        with pytest.raises(LipSyncError) as ei:
            aligner.align(
                audio_path=audio,
                dialogue="hi",
                language="en",
                speaker_id="n",
                source_index=0,
                out_dir=tmp_path / "out",
            )
        assert "rhubarb" in str(ei.value).lower() or "aligner" in str(ei.value).lower()


class TestEvalVoicesRegistry:
    def test_three_public_eval_voices(self):
        reg = load_fish_eval_voices()
        assert reg["technical_evaluation_only"] is True
        assert reg["voice_consent_and_commercial_rights_confirmed"] is False
        voices = {v["role"]: v for v in reg["voices"]}
        assert voices["narrator"]["reference_id"] == "fd176117735446968cca7911ee4da42b"
        assert voices["alice"]["reference_id"] == "2a9605eeafe84974b5b20628d42c0060"
        assert voices["bob"]["reference_id"] == "3d208bc3930245468ff4f69d346d7618"
        assert "as_of" in reg
        # Must not be implied production defaults at package root defaults.
        assert reg.get("production_default") is not True


class TestDemoCliLipsyncWiring:
    def test_disabled_legacy_behavior_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
    ):
        monkeypatch.delenv("FISH_API_KEY", raising=False)
        monkeypatch.delenv("RHUBARB_BIN", raising=False)
        out = tmp_path / "cli-dry"
        code = demo_main(
            [
                "--dry-run",
                "--voice",
                "narrator=n",
                "--voice",
                "alice=a",
                "--voice",
                "bob=b",
                "--out-dir",
                str(out),
            ]
        )
        assert code == 0
        data = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        assert data["dry_run"] is True
        assert list(out.glob("*.wav")) == []
        for seg in data["segments"]:
            assert "lipsync" not in seg or seg.get("lipsync") is None

    def test_dry_run_plus_lipsync_no_fake_sidecar(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("FISH_API_KEY", raising=False)
        fake = _fake_rhubarb(tmp_path, duration=0.5)
        out = tmp_path / "cli-dry-ls"
        code = demo_main(
            [
                "--dry-run",
                "--lipsync",
                "--rhubarb-bin",
                str(fake),
                "--voice",
                "narrator=n",
                "--voice",
                "alice=a",
                "--voice",
                "bob=b",
                "--out-dir",
                str(out),
            ]
        )
        assert code == 0
        data = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        assert data["dry_run"] is True
        # Must not claim alignment succeeded.
        assert data.get("lipsync_enabled") in (False, None) or data.get(
            "lipsync_status"
        ) in ("skipped_dry_run", "not_run", None)
        for seg in data["segments"]:
            ls = seg.get("lipsync")
            if ls is not None:
                assert ls.get("aligned") is not True
                assert ls.get("sidecar_path") in (None, "")
        assert list(out.rglob("*lipsync*.json")) == []
        assert list(out.glob("*.wav")) == []

    def test_lipsync_manifest_wiring_with_prebuilt_wav(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Exercise align path used by demo without live Fish.

        synthesize_scene path is covered via a small helper if exported;
        here we call RhubarbAligner the same way the CLI should after synth.
        """
        from traitorsim.voice.fish_roundtable_demo import (
            apply_lipsync_to_manifest_entry,
            build_demo_segments,
        )

        audio = tmp_path / "seg.wav"
        audio.write_bytes(build_silent_wav(duration_ms=500))
        fake = _fake_rhubarb(tmp_path, duration=0.5)
        segs = build_demo_segments({"narrator": "n", "alice": "a", "bob": "b"})
        seg = segs[0]
        entry: Dict[str, Any] = {
            "source_index": 0,
            "speaker_id": seg.speaker_id,
            "path": str(audio),
            "sha256": sha256_hex(audio.read_bytes()),
            "duration_ms": 500,
            "is_dry_run": False,
        }
        aligner = RhubarbAligner(executable=fake, timeout_s=10.0)
        updated = apply_lipsync_to_manifest_entry(
            entry,
            dialogue=seg.text,  # untagged public text
            language="en",
            aligner=aligner,
            out_dir=tmp_path / "ls-out",
        )
        assert updated["lipsync"]["aligned"] is True
        assert updated["lipsync"]["timing_provenance"] == "audio_aligned"
        assert not Path(updated["lipsync"]["sidecar_path"]).is_absolute()
        assert not Path(updated["lipsync"]["normalized_audio_path"]).is_absolute()
        sidecar_path = (tmp_path / updated["lipsync"]["sidecar_path"]).resolve()
        normalized_path = (
            tmp_path / updated["lipsync"]["normalized_audio_path"]
        ).resolve()
        assert sidecar_path.is_file()
        assert normalized_path.is_file()
        side = json.loads(sidecar_path.read_text(encoding="utf-8"))
        assert seg.text not in json.dumps(side)
        assert side["text_sha256"] == hashlib.sha256(seg.text.encode()).hexdigest()

    def test_missing_aligner_fail_closed_on_cli(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
    ):
        monkeypatch.delenv("FISH_API_KEY", raising=False)
        monkeypatch.delenv("RHUBARB_BIN", raising=False)
        out = tmp_path / "cli-missing"
        # dry-run with lipsync and no bin should not crash claiming success;
        # if non-dry requires bin, missing bin fails closed.
        code = demo_main(
            [
                "--dry-run",
                "--lipsync",
                "--voice",
                "narrator=n",
                "--voice",
                "alice=a",
                "--voice",
                "bob=b",
                "--out-dir",
                str(out),
            ]
        )
        # Dry-run may succeed without bin if it skips alignment truthfully.
        assert code in (0, 2)
        if code == 0:
            data = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            assert data["dry_run"] is True
            assert list(out.rglob("*lipsync*.json")) == []


@pytest.mark.integration
def test_opt_in_real_rhubarb_if_present(tmp_path: Path):
    """Opt-in: only runs when RHUBARB_BIN points at a real executable."""
    bin_path = os.environ.get("RHUBARB_BIN", "").strip()
    if not bin_path or not Path(bin_path).is_file():
        pytest.skip("RHUBARB_BIN not set to a real binary")
    audio = tmp_path / "src.wav"
    # Real Rhubarb needs actual speech-like audio ideally; silent may yield X cues.
    # Use a short silent WAV — if aligner rejects empty speech, skip.
    audio.write_bytes(build_silent_wav(duration_ms=800, sample_rate=44100))
    aligner = RhubarbAligner(executable=bin_path, timeout_s=60.0)
    try:
        sidecar = aligner.align(
            audio_path=audio,
            dialogue="Hello there friend.",
            language="en",
            speaker_id="tester",
            source_index=0,
            out_dir=tmp_path / "real-out",
        )
    except LipSyncError as exc:
        # Silent audio may legitimately produce empty/unusable cues.
        pytest.skip(f"real rhubarb could not align silent fixture: {exc}")
    assert sidecar.mouth_cues
    assert Path(sidecar.sidecar_path).is_file()

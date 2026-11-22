"""Tests for Fish Audio S2.1 Pro vertical slice.

Injected fake HTTP transport only. No network. No multi-agent simulation.
WAV fixtures built in-memory.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping

import pytest

from traitorsim.voice.fish_audio_client import (
    FISH_AUDIO_DEFAULT_MODEL,
    FISH_AUDIO_PROVIDER,
    FISH_AUDIO_TTS_URL,
    FishAudioClient,
    HttpResponse,
    create_fish_client,
)
from traitorsim.voice.fish_roundtable_demo import (
    build_demo_segments,
    main as demo_main,
    parse_voice_args,
    synthesize_scene,
)
from traitorsim.voice.models import DialogueSegment
from traitorsim.voice.tts_boundary import (
    TTSSynthesizer,
    VoiceAdapterError,
    VoiceErrorClassification,
    classify_http_status,
    estimate_word_timings,
    format_voice_error_message,
    sha256_hex,
    synthesis_cache_key,
)
from traitorsim.voice.wav_utils import build_silent_wav, parse_wav

API_KEY = "test-fish-key-do-not-leak"


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    d = tmp_path / "fish-out"
    d.mkdir()
    return d


def _wav_response(wav: bytes, status: int = 200) -> HttpResponse:
    return HttpResponse(status=status, body=wav, headers={"content-type": "audio/wav"})


class _CapturingTransport:
    def __init__(self, handler):
        self.calls: List[Dict[str, Any]] = []
        self._handler = handler

    def __call__(
        self,
        url: str,
        headers: Mapping[str, str],
        json_body: Mapping[str, Any],
    ) -> HttpResponse:
        self.calls.append(
            {"url": url, "headers": dict(headers), "body": dict(json_body)}
        )
        return self._handler(url, headers, json_body)


def _capturing_transport(handler) -> _CapturingTransport:
    return _CapturingTransport(handler)


class TestWavFixtures:
    def test_build_and_parse_duration(self):
        wav = build_silent_wav(duration_ms=500, sample_rate=24000)
        info = parse_wav(wav)
        assert info.sample_rate == 24000
        assert abs(info.duration_ms - 500) < 1.0
        assert len(wav) > 44

    def test_accepts_fish_streaming_wav_sentinel_sizes(self):
        wav = bytearray(build_silent_wav(duration_ms=500, sample_rate=44100))
        # Observed from the live Fish S2.1 Pro HTTP response on 2026-07-29.
        wav[4:8] = (0xFFFFFF24).to_bytes(4, "little")
        wav[40:44] = (0xFFFFFF00).to_bytes(4, "little")
        info = parse_wav(wav)
        assert info.data_byte_length == len(wav) - 44
        assert abs(info.duration_ms - 500) < 1.0

    def test_rejects_empty_and_non_wav(self):
        with pytest.raises(ValueError):
            parse_wav(b"")
        with pytest.raises(ValueError):
            parse_wav(b"not a wav file!!!!!!!!!!!!!!")


class TestFishAudioClient:
    def test_request_shape_and_key_not_in_body_or_result(self, out_dir: Path):
        wav = build_silent_wav(duration_ms=250)
        transport = _capturing_transport(lambda u, h, b: _wav_response(wav))

        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        result = client.synthesize("hello there", "voice-1")

        assert len(transport.calls) == 1
        call = transport.calls[0]
        assert call["url"] == FISH_AUDIO_TTS_URL
        assert call["headers"]["Authorization"] == f"Bearer {API_KEY}"
        assert call["headers"]["Content-Type"] == "application/json"
        assert call["headers"]["model"] == FISH_AUDIO_DEFAULT_MODEL
        assert call["body"] == {
            "text": "hello there",
            "reference_id": "voice-1",
            "format": "wav",
            "sample_rate": 44100,
            "normalize": True,
            "latency": "balanced",
        }
        body_json = json.dumps(call["body"])
        assert API_KEY not in body_json
        result_json = json.dumps(result.to_dict())
        assert API_KEY not in result_json
        assert result.asset.provider == FISH_AUDIO_PROVIDER
        assert result.asset.model == FISH_AUDIO_DEFAULT_MODEL
        assert result.asset.cache_hit is False
        assert result.asset.timing_provenance.value == "estimated"
        assert "Authorization" not in result_json

    def test_emotion_tags_preserved_in_text(self, out_dir: Path):
        wav = build_silent_wav(duration_ms=200)
        transport = _capturing_transport(lambda u, h, b: _wav_response(wav))
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        seg = DialogueSegment(
            speaker_id="alice",
            voice_id="v1",
            text="I didn't do it!",
            emotion_tags=["nervous", "defensive"],
        )
        tagged = seg.to_tagged_text()
        client.synthesize(tagged, "v1")
        assert (
            transport.calls[0]["body"]["text"] == "[nervous][defensive] I didn't do it!"
        )

    def test_true_wav_duration_hash_and_path(self, out_dir: Path):
        wav = build_silent_wav(duration_ms=800, sample_rate=16000)
        expected_hash = sha256_hex(wav)
        expected_duration_ms = int(round(parse_wav(wav).duration_ms))
        transport = _capturing_transport(lambda u, h, b: _wav_response(wav))
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        result = client.synthesize("a b c d e f g h", "v")
        assert result.asset.sha256 == expected_hash
        assert result.asset.byte_length == len(wav)
        assert result.asset.duration_ms == expected_duration_ms
        on_disk = Path(result.asset.path).read_bytes()
        assert hashlib.sha256(on_disk).hexdigest() == expected_hash
        assert result.word_timings
        assert result.word_timings[-1].end_ms == expected_duration_ms
        assert all(t.provenance.value == "estimated" for t in result.word_timings)

    def test_cache_hit_avoids_second_call(self, out_dir: Path):
        wav = build_silent_wav(duration_ms=300)
        transport = _capturing_transport(lambda u, h, b: _wav_response(wav))
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        first = client.synthesize("cache me", "voice-x")
        assert first.asset.cache_hit is False
        assert len(transport.calls) == 1
        second = client.synthesize("cache me", "voice-x")
        assert second.asset.cache_hit is True
        assert len(transport.calls) == 1
        assert second.asset.sha256 == first.asset.sha256
        assert second.asset.path == first.asset.path

    def test_config_change_misses_cache(self, out_dir: Path):
        wav = build_silent_wav(duration_ms=200)
        transport = _capturing_transport(lambda u, h, b: _wav_response(wav))
        a = FishAudioClient(
            api_key=API_KEY,
            out_dir=out_dir,
            latency="balanced",
            transport=transport,
        )
        a.synthesize("same text", "v")
        assert len(transport.calls) == 1
        b = FishAudioClient(
            api_key=API_KEY,
            out_dir=out_dir,
            latency="low",
            transport=transport,
        )
        miss = b.synthesize("same text", "v")
        assert len(transport.calls) == 2
        assert miss.asset.cache_hit is False

    def test_rejects_empty_audio_no_cache(self, out_dir: Path):
        transport = _capturing_transport(lambda u, h, b: _wav_response(b""))
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        with pytest.raises(VoiceAdapterError) as ei:
            client.synthesize("x", "v")
        assert ei.value.classification == VoiceErrorClassification.INVALID_AUDIO
        assert list(out_dir.glob("*.wav")) == []

    def test_rejects_malformed_audio_no_cache(self, out_dir: Path):
        transport = _capturing_transport(
            lambda u, h, b: _wav_response(b"RIFF....notreallywave")
        )
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        with pytest.raises(VoiceAdapterError) as ei:
            client.synthesize("x", "v")
        assert ei.value.classification == VoiceErrorClassification.INVALID_AUDIO
        assert list(out_dir.glob("*.wav")) == []

    @pytest.mark.parametrize(
        "status,expected",
        [
            (401, VoiceErrorClassification.AUTH),
            (403, VoiceErrorClassification.AUTH),
            (402, VoiceErrorClassification.QUOTA),
            (429, VoiceErrorClassification.RATE_LIMIT),
            (400, VoiceErrorClassification.BAD_REQUEST),
            (422, VoiceErrorClassification.BAD_REQUEST),
            (500, VoiceErrorClassification.UPSTREAM),
            (503, VoiceErrorClassification.UPSTREAM),
        ],
    )
    def test_status_error_classification(
        self, out_dir: Path, status: int, expected: VoiceErrorClassification
    ):
        transport = _capturing_transport(
            lambda u, h, b: HttpResponse(status=status, body=b"err", headers={})
        )
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        with pytest.raises(VoiceAdapterError) as ei:
            client.synthesize("x", "v")
        assert ei.value.classification == expected
        assert ei.value.status == status
        assert API_KEY not in str(ei.value)
        assert "Bearer" not in str(ei.value) or "[redacted]" in str(ei.value)
        err_dict = ei.value.to_dict()
        assert API_KEY not in json.dumps(err_dict)

    def test_quota_body_marker_classification(self, out_dir: Path):
        transport = _capturing_transport(
            lambda u, h, b: HttpResponse(
                status=400,
                body=b'{"error":"insufficient_quota"}',
                headers={},
            )
        )
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        with pytest.raises(VoiceAdapterError) as ei:
            client.synthesize("x", "v")
        assert ei.value.classification == VoiceErrorClassification.QUOTA
        # body must not appear in message
        assert "insufficient_quota" not in str(ei.value)

    def test_quota_marker_overrides_403_auth_classification(self, out_dir: Path):
        transport = _capturing_transport(
            lambda u, h, b: HttpResponse(
                status=403,
                body=b'{"error":"quota exceeded"}',
                headers={},
            )
        )
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        with pytest.raises(VoiceAdapterError) as ei:
            client.synthesize("x", "v")
        assert ei.value.classification == VoiceErrorClassification.QUOTA
        assert "quota exceeded" not in str(ei.value)

    def test_abort_no_cache(self, out_dir: Path):
        wav = build_silent_wav(duration_ms=100)
        transport = _capturing_transport(lambda u, h, b: _wav_response(wav))
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        with pytest.raises(VoiceAdapterError) as ei:
            client.synthesize("x", "v", aborted=True)
        assert ei.value.classification == VoiceErrorClassification.ABORTED
        assert len(transport.calls) == 0
        assert list(out_dir.glob("*.wav")) == []

    def test_missing_key_fail_closed(
        self, out_dir: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("FISH_API_KEY", raising=False)
        with pytest.raises(VoiceAdapterError) as ei:
            FishAudioClient(out_dir=out_dir)
        assert ei.value.classification == VoiceErrorClassification.AUTH
        assert "failing closed" in str(ei.value).lower() or "FISH_API_KEY" in str(
            ei.value
        )

    def test_explicit_dry_run_no_fake_wav(
        self, out_dir: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("FISH_API_KEY", raising=False)
        transport = _capturing_transport(lambda u, h, b: _wav_response(b""))
        client = FishAudioClient(out_dir=out_dir, dry_run=True, transport=transport)
        result = client.synthesize("hello", "v")
        assert result.is_dry_run is True
        assert result.asset.path == ""
        assert result.asset.sha256 == ""
        assert len(transport.calls) == 0
        assert list(out_dir.glob("*.wav")) == []

    def test_implements_protocol(self, out_dir: Path):
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, dry_run=True)
        assert isinstance(client, TTSSynthesizer)

    def test_repr_hides_key(self, out_dir: Path):
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, dry_run=True)
        assert API_KEY not in repr(client)
        # public serialization surface
        assert (
            not hasattr(client, "api_key")
            or getattr(client, "api_key", None) != API_KEY
        )


class TestCacheKey:
    def test_binds_provider_model_voice_text_config(self):
        a = synthesis_cache_key(
            provider="fish-audio",
            model="s2.1-pro-free",
            voice_id="v1",
            text="hi",
            format="wav",
            config={"latency": "balanced", "normalize": True},
        )
        b = synthesis_cache_key(
            provider="fish-audio",
            model="s2.1-pro-free",
            voice_id="v1",
            text="hi",
            format="wav",
            config={"normalize": True, "latency": "balanced"},
        )
        assert a == b
        c = synthesis_cache_key(
            provider="fish-audio",
            model="s2.1-pro-free",
            voice_id="v1",
            text="hi!",
            format="wav",
            config={"latency": "balanced", "normalize": True},
        )
        assert a != c


class TestEstimateTimings:
    def test_spans_duration(self):
        timings = estimate_word_timings("one two three", 300)
        assert len(timings) == 3
        assert timings[0].start_ms == 0
        assert timings[-1].end_ms == 300
        assert all(t.provenance.value == "estimated" for t in timings)


class TestRoundTableDemo:
    def test_parse_voice_args(self):
        m = parse_voice_args(["narrator=ref_n", "alice=ref_a", "bob=ref_b"])
        assert m == {"narrator": "ref_n", "alice": "ref_a", "bob": "ref_b"}
        with pytest.raises(ValueError):
            parse_voice_args(["nope"])

    def test_build_demo_segments_emotion_tags(self):
        segs = build_demo_segments({"narrator": "n", "alice": "a", "bob": "b"})
        assert len(segs) == 3
        tagged = segs[1].to_tagged_text()
        assert tagged.startswith("[suspicious][confident]")

    def test_synthesize_scene_manifest_safety(self, out_dir: Path):
        wav = build_silent_wav(duration_ms=150)
        transport = _capturing_transport(lambda u, h, b: _wav_response(wav))
        client = FishAudioClient(api_key=API_KEY, out_dir=out_dir, transport=transport)
        segs = build_demo_segments({"narrator": "n1", "alice": "a1", "bob": "b1"})
        manifest = synthesize_scene(client, segs)
        dumped = json.dumps(manifest)
        assert API_KEY not in dumped
        assert "Authorization" not in dumped
        assert manifest["segment_count"] == 3
        assert all(s["timing_provenance"] == "estimated" for s in manifest["segments"])
        assert all(s["provider"] == FISH_AUDIO_PROVIDER for s in manifest["segments"])
        assert all("text_hash" in s for s in manifest["segments"])
        # emotion tags preserved in request text
        texts = [c["body"]["text"] for c in transport.calls]
        assert any("[dramatic]" in t for t in texts)
        assert any("[suspicious]" in t for t in texts)

    def test_cli_missing_key_fail_closed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
    ):
        monkeypatch.delenv("FISH_API_KEY", raising=False)
        out = tmp_path / "cli-out"
        code = demo_main(
            [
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
        assert code == 2
        err = capsys.readouterr().err
        assert "FISH_API_KEY" in err
        assert not out.exists() or list(out.iterdir()) == []

    def test_cli_dry_run_marked_no_wav(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
    ):
        monkeypatch.delenv("FISH_API_KEY", raising=False)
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
        manifest_path = out / "manifest.json"
        assert manifest_path.is_file()
        data = json.loads(manifest_path.read_text())
        assert data["dry_run"] is True
        assert all(s.get("is_dry_run") for s in data["segments"])
        assert list(out.glob("*.wav")) == []
        out_text = capsys.readouterr().out + capsys.readouterr().err
        assert "DRY-RUN" in out_text or data.get("note", "").startswith("DRY-RUN")

    def test_cli_rejects_manifest_path_escape(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
    ):
        monkeypatch.delenv("FISH_API_KEY", raising=False)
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
                "--manifest-name",
                "../escaped.json",
            ]
        )
        assert code == 2
        assert "must be a filename" in capsys.readouterr().err
        assert not (tmp_path / "escaped.json").exists()

    def test_cli_with_injected_env_key_uses_transport_via_unit_path(
        self, out_dir: Path, monkeypatch: pytest.MonkeyPatch
    ):
        # Full CLI path uses real transport; unit-level synthesize_scene covers
        # success path. Here verify env key resolution on client factory.
        monkeypatch.setenv("FISH_API_KEY", API_KEY)
        wav = build_silent_wav(duration_ms=100)
        transport = _capturing_transport(lambda u, h, b: _wav_response(wav))
        client = create_fish_client(out_dir=out_dir, transport=transport)
        assert client.api_key_configured
        result = client.synthesize("hi", "v")
        assert result.asset.byte_length == len(wav)
        assert API_KEY not in json.dumps(result.to_dict())


class TestErrorHelpers:
    def test_format_scrubs_bearer(self):
        msg = format_voice_error_message(
            "fish-audio",
            VoiceErrorClassification.AUTH,
            401,
            "got Bearer super-secret-token oops",
        )
        assert "super-secret-token" not in msg
        assert "Bearer [redacted]" in msg

    def test_classify_helpers(self):
        c, r = classify_http_status(429)
        assert c == VoiceErrorClassification.RATE_LIMIT
        assert r is True

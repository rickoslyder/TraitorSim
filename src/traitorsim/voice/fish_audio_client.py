"""Fish Audio S2.1 Pro TTS client for TraitorSim.

POST https://api.fish.audio/v1/tts
Headers: Authorization Bearer, Content-Type application/json, model
Default model: s2.1-pro-free
Default body: text, reference_id, format wav, sample_rate 44100,
normalize true, latency balanced.

Non-authoritative projection only — never blocks core game logic unless an
explicit batch renderer / demo CLI invokes this client.

Credentials:
- api_key may be passed explicitly or read from FISH_API_KEY
- missing key fails closed unless dry_run=True is requested explicitly
- key is never logged, serialized, or returned in results/errors
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional, Union

from .tts_boundary import (
    AudioAsset,
    AudioAssetCache,
    ProviderSynthesisResult,
    TimingProvenance,
    TTSSynthesizer,
    VoiceAdapterError,
    VoiceErrorClassification,
    classify_http_status,
    estimate_word_timings,
    format_voice_error_message,
    sha256_hex,
    synthesis_cache_key,
)
from .wav_utils import parse_wav

logger = logging.getLogger(__name__)

FISH_AUDIO_TTS_URL = "https://api.fish.audio/v1/tts"
FISH_AUDIO_DEFAULT_MODEL = "s2.1-pro-free"
FISH_AUDIO_PROVIDER = "fish-audio"
FISH_API_KEY_ENV = "FISH_API_KEY"

FishLatency = str  # "low" | "balanced" | "normal"


@dataclass(frozen=True)
class HttpResponse:
    """Minimal HTTP response used by the injectable transport."""

    status: int
    body: bytes
    headers: Mapping[str, str]


# Transport signature: (url, headers, json_body) -> HttpResponse
HttpTransport = Callable[[str, Mapping[str, str], Mapping[str, Any]], HttpResponse]


def _default_transport(
    url: str, headers: Mapping[str, str], json_body: Mapping[str, Any]
) -> HttpResponse:
    """urllib-based default transport (no third-party HTTP dependency)."""
    data = json.dumps(dict(json_body)).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers=dict(headers),
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = resp.read()
            status = getattr(resp, "status", None) or resp.getcode()
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return HttpResponse(status=int(status), body=body, headers=resp_headers)
    except urllib.error.HTTPError as exc:
        body = exc.read() if hasattr(exc, "read") else b""
        try:
            body = body if isinstance(body, (bytes, bytearray)) else bytes(body or b"")
        except Exception:
            body = b""
        return HttpResponse(status=int(exc.code), body=bytes(body), headers={})


class FishAudioClient:
    """Fish Audio S2 TTS client with content-addressed WAV cache.

    Implements the provider-neutral ``TTSSynthesizer`` protocol. Inject
    ``transport`` in tests — never performs live network I/O from unit tests.
    """

    provider = FISH_AUDIO_PROVIDER

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        out_dir: Union[str, Path],
        model: str = FISH_AUDIO_DEFAULT_MODEL,
        latency: str = "balanced",
        sample_rate: int = 44100,
        normalize: bool = True,
        audio_format: str = "wav",
        dry_run: bool = False,
        transport: Optional[HttpTransport] = None,
        log_requests: bool = True,
    ):
        """Initialize the Fish Audio client.

        Args:
            api_key: Explicit API key. Falls back to FISH_API_KEY env var.
            out_dir: Directory for content-addressed WAV assets.
            model: Fish model id (default s2.1-pro-free).
            latency: low | balanced | normal.
            sample_rate: Requested sample rate (default 44100).
            normalize: Fish normalize flag.
            audio_format: Output format (default wav).
            dry_run: Explicit dry-run only — no silent fallback. When True,
                synthesize returns a marked dry-run result with no fake WAV
                claiming to be real audio, and no network call.
            transport: Injectable HTTP transport for tests.
            log_requests: Whether to log non-secret request metadata.
        """
        resolved_key = (
            api_key if api_key is not None else os.environ.get(FISH_API_KEY_ENV)
        )
        self._api_key = (resolved_key or "").strip() or None
        self.dry_run = bool(dry_run)
        if not self._api_key and not self.dry_run:
            raise VoiceAdapterError(
                provider=FISH_AUDIO_PROVIDER,
                classification=VoiceErrorClassification.AUTH,
                message=(
                    "FishAudioClient requires FISH_API_KEY or an explicit api_key. "
                    "Failing closed (no silent dry-run). Pass dry_run=True only when "
                    "an explicit dry-run was requested."
                ),
                retryable=False,
            )

        if not out_dir:
            raise ValueError(
                "FishAudioClient requires out_dir for content-addressed audio"
            )

        self.out_dir = Path(out_dir).resolve()
        self.model = model
        self.latency = latency
        self.sample_rate = sample_rate
        self.normalize = normalize
        self.audio_format = audio_format
        if self.audio_format != "wav":
            raise ValueError(
                "FishAudioClient currently supports only WAV so duration and "
                "cache validation remain evidence-backed"
            )
        if self.latency not in ("low", "balanced", "normal"):
            raise ValueError("latency must be one of: low, balanced, normal")
        if self.sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        self._transport = transport or _default_transport
        self.log_requests = log_requests
        self._cache = AudioAssetCache(self.out_dir)

    # Keep api_key off of repr/dir surfaces used for accidental serialization.
    @property
    def api_key_configured(self) -> bool:
        return bool(self._api_key)

    def __repr__(self) -> str:
        return (
            f"FishAudioClient(model={self.model!r}, latency={self.latency!r}, "
            f"dry_run={self.dry_run}, api_key_configured={self.api_key_configured})"
        )

    def _config_dict(self) -> Dict[str, Any]:
        return {
            "latency": self.latency,
            "normalize": self.normalize,
            "sample_rate": self.sample_rate,
        }

    def _cache_key(self, text: str, voice_id: str) -> str:
        return synthesis_cache_key(
            provider=FISH_AUDIO_PROVIDER,
            model=self.model,
            voice_id=voice_id,
            text=text,
            format=self.audio_format,
            config=self._config_dict(),
        )

    def synthesize(
        self,
        text: str,
        voice_id: str,
        *,
        aborted: bool = False,
    ) -> ProviderSynthesisResult:
        """Synthesize text with a Fish reference_id voice.

        Emotion tags in ``text`` (e.g. ``[nervous] hello``) are preserved
        verbatim and sent as the request text.
        """
        if not text.strip():
            raise ValueError("text must not be empty")
        if not voice_id.strip():
            raise ValueError("voice_id must not be empty")
        if aborted:
            raise self._abort_error()

        cache_key = self._cache_key(text, voice_id)

        if self.dry_run:
            # Explicit dry-run: no network, no fake WAV claiming to be real.
            return ProviderSynthesisResult(
                asset=AudioAsset(
                    path="",
                    sha256="",
                    byte_length=0,
                    duration_s=0.0,
                    duration_ms=0,
                    format=self.audio_format,
                    provider=FISH_AUDIO_PROVIDER,
                    model=self.model,
                    voice_id=voice_id,
                    cache_hit=False,
                    latency_ms=None,
                    timing_provenance=TimingProvenance.ESTIMATED,
                ),
                word_timings=[],
                text=text,
                is_dry_run=True,
            )

        cached = self._cache.read(cache_key, self.audio_format)
        if cached is not None:
            return self._result_from_bytes(
                cached,
                text=text,
                voice_id=voice_id,
                cache_hit=True,
                cache_key=cache_key,
                latency_ms=0.0,
            )

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "model": self.model,
        }
        body: Dict[str, Any] = {
            "text": text,
            "reference_id": voice_id,
            "format": self.audio_format,
            "sample_rate": self.sample_rate,
            "normalize": self.normalize,
            "latency": self.latency,
        }

        if self.log_requests:
            logger.info(
                "Fish TTS request: chars=%s voice=%s model=%s latency=%s",
                len(text),
                voice_id,
                self.model,
                self.latency,
            )

        start = time.perf_counter()
        try:
            response = self._transport(FISH_AUDIO_TTS_URL, headers, body)
        except Exception as exc:
            if aborted or _is_abort_error(exc):
                raise self._abort_error() from exc
            raise VoiceAdapterError(
                provider=FISH_AUDIO_PROVIDER,
                classification=VoiceErrorClassification.UPSTREAM,
                message=format_voice_error_message(
                    FISH_AUDIO_PROVIDER,
                    VoiceErrorClassification.UPSTREAM,
                    detail="transport failure",
                ),
                retryable=True,
            ) from exc

        latency_ms = (time.perf_counter() - start) * 1000.0

        if aborted:
            raise self._abort_error()

        if response.status != 200:
            # Read body only for quota marker classification; never include it
            # in the error message (may echo secrets).
            body_text = ""
            try:
                body_text = response.body.decode("utf-8", errors="replace")[:2000]
            except Exception:
                body_text = ""
            classification, retryable = classify_http_status(response.status, body_text)
            raise VoiceAdapterError(
                provider=FISH_AUDIO_PROVIDER,
                classification=classification,
                status=response.status,
                retryable=retryable,
                message=format_voice_error_message(
                    FISH_AUDIO_PROVIDER, classification, response.status
                ),
            )

        audio_bytes = bytes(response.body)
        if not audio_bytes:
            raise VoiceAdapterError(
                provider=FISH_AUDIO_PROVIDER,
                classification=VoiceErrorClassification.INVALID_AUDIO,
                status=response.status,
                retryable=False,
                message=format_voice_error_message(
                    FISH_AUDIO_PROVIDER,
                    VoiceErrorClassification.INVALID_AUDIO,
                    response.status,
                    "empty body",
                ),
            )

        # Validate before caching so bad payloads never become hits.
        self._assert_valid_audio(audio_bytes)

        if aborted:
            raise self._abort_error()

        self._cache.write(cache_key, self.audio_format, audio_bytes)
        return self._result_from_bytes(
            audio_bytes,
            text=text,
            voice_id=voice_id,
            cache_hit=False,
            cache_key=cache_key,
            latency_ms=latency_ms,
        )

    def _assert_valid_audio(self, audio_bytes: bytes) -> None:
        if self.audio_format != "wav":
            return
        try:
            parse_wav(audio_bytes)
        except ValueError as exc:
            raise VoiceAdapterError(
                provider=FISH_AUDIO_PROVIDER,
                classification=VoiceErrorClassification.INVALID_AUDIO,
                retryable=False,
                message=format_voice_error_message(
                    FISH_AUDIO_PROVIDER,
                    VoiceErrorClassification.INVALID_AUDIO,
                    detail=str(exc),
                ),
            ) from exc

    def _result_from_bytes(
        self,
        audio_bytes: bytes,
        *,
        text: str,
        voice_id: str,
        cache_hit: bool,
        cache_key: str,
        latency_ms: Optional[float],
    ) -> ProviderSynthesisResult:
        try:
            info = parse_wav(audio_bytes)
        except ValueError as exc:
            raise VoiceAdapterError(
                provider=FISH_AUDIO_PROVIDER,
                classification=VoiceErrorClassification.INVALID_AUDIO,
                retryable=False,
                message=format_voice_error_message(
                    FISH_AUDIO_PROVIDER,
                    VoiceErrorClassification.INVALID_AUDIO,
                    detail=str(exc),
                ),
            ) from exc

        duration_ms = int(round(info.duration_ms))
        word_timings = estimate_word_timings(
            text,
            float(duration_ms),
            provenance=TimingProvenance.ESTIMATED,
        )
        path = str(self._cache.path_for(cache_key, self.audio_format))
        asset = AudioAsset(
            path=path,
            sha256=sha256_hex(audio_bytes),
            byte_length=len(audio_bytes),
            duration_s=round(info.duration_s, 6),
            duration_ms=duration_ms,
            format=self.audio_format,
            provider=FISH_AUDIO_PROVIDER,
            model=self.model,
            voice_id=voice_id,
            cache_hit=cache_hit,
            latency_ms=latency_ms,
            timing_provenance=TimingProvenance.ESTIMATED,
        )
        return ProviderSynthesisResult(
            asset=asset,
            word_timings=word_timings,
            text=text,
            is_dry_run=False,
        )

    def _abort_error(self) -> VoiceAdapterError:
        return VoiceAdapterError(
            provider=FISH_AUDIO_PROVIDER,
            classification=VoiceErrorClassification.ABORTED,
            retryable=False,
            message=format_voice_error_message(
                FISH_AUDIO_PROVIDER, VoiceErrorClassification.ABORTED
            ),
        )


def _is_abort_error(exc: BaseException) -> bool:
    name = type(exc).__name__
    if name in ("AbortError", "CancelledError"):
        return True
    code = getattr(exc, "code", None)
    return code in ("ABORT_ERR", "aborted")


def create_fish_client(
    *,
    api_key: Optional[str] = None,
    out_dir: Union[str, Path],
    dry_run: bool = False,
    model: str = FISH_AUDIO_DEFAULT_MODEL,
    latency: str = "balanced",
    transport: Optional[HttpTransport] = None,
) -> FishAudioClient:
    """Factory for FishAudioClient."""
    return FishAudioClient(
        api_key=api_key,
        out_dir=out_dir,
        dry_run=dry_run,
        model=model,
        latency=latency,
        transport=transport,
    )


# Structural check: FishAudioClient satisfies TTSSynthesizer.
def _assert_protocol() -> None:
    _: TTSSynthesizer

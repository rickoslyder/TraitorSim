"""Provider-neutral TTS synthesis boundary.

Removes hard ElevenLabs coupling for new providers without rewriting the
existing ElevenLabs client or public imports. New adapters implement
``TTSSynthesizer`` and return immutable ``AudioAsset`` + metadata.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import (
    Any,
    Dict,
    List,
    Mapping,
    Optional,
    Protocol,
    Tuple,
    Union,
    runtime_checkable,
)

BytesLike = Union[bytes, bytearray, memoryview]


class TimingProvenance(str, Enum):
    """How word timings / mouth cues were obtained."""

    PROVIDER = "provider"
    ESTIMATED = "estimated"
    # Post-TTS audio alignment (e.g. Rhubarb). Not provider-supplied timestamps.
    AUDIO_ALIGNED = "audio_aligned"


class VoiceErrorClassification(str, Enum):
    AUTH = "auth"
    QUOTA = "quota"
    RATE_LIMIT = "rate_limit"
    BAD_REQUEST = "bad_request"
    UPSTREAM = "upstream"
    ABORTED = "aborted"
    INVALID_AUDIO = "invalid_audio"


@dataclass(frozen=True)
class WordTiming:
    """Approximate or provider-supplied word timing."""

    word: str
    start_ms: int
    end_ms: int
    provenance: TimingProvenance = TimingProvenance.ESTIMATED

    def to_dict(self) -> Dict[str, Any]:
        return {
            "word": self.word,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "provenance": self.provenance.value,
        }


@dataclass(frozen=True)
class AudioAsset:
    """Immutable descriptor of a synthesized audio file on disk.

    Never includes credentials or Authorization material.
    """

    path: str
    sha256: str
    byte_length: int
    duration_s: float
    duration_ms: int
    format: str
    provider: str
    model: str
    voice_id: str
    cache_hit: bool
    latency_ms: Optional[float] = None
    timing_provenance: TimingProvenance = TimingProvenance.ESTIMATED

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "byte_length": self.byte_length,
            "duration_s": self.duration_s,
            "duration_ms": self.duration_ms,
            "format": self.format,
            "provider": self.provider,
            "model": self.model,
            "voice_id": self.voice_id,
            "cache_hit": self.cache_hit,
            "latency_ms": self.latency_ms,
            "timing_provenance": self.timing_provenance.value,
        }


@dataclass(frozen=True)
class ProviderSynthesisResult:
    """Result from a provider-neutral synthesis call."""

    asset: AudioAsset
    word_timings: List[WordTiming] = field(default_factory=list)
    text: str = ""
    is_dry_run: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "asset": self.asset.to_dict(),
            "word_timings": [w.to_dict() for w in self.word_timings],
            "text": self.text,
            "is_dry_run": self.is_dry_run,
        }


class VoiceAdapterError(Exception):
    """Typed failure from a voice backend.

    Messages may include provider/status/classification but must never include
    credentials or raw response bodies that could echo secrets.
    """

    def __init__(
        self,
        *,
        provider: str,
        classification: VoiceErrorClassification,
        message: str,
        status: Optional[int] = None,
        retryable: Optional[bool] = None,
    ):
        self.provider = provider
        self.classification = classification
        self.status = status
        if retryable is None:
            retryable = classification in (
                VoiceErrorClassification.RATE_LIMIT,
                VoiceErrorClassification.UPSTREAM,
            )
        self.retryable = retryable
        super().__init__(message)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "classification": self.classification.value,
            "status": self.status,
            "retryable": self.retryable,
            "message": str(self),
        }


_QUOTA_MARKERS = (
    "insufficient credit",
    "insufficient_quota",
    "quota exceeded",
    "quota_exceeded",
    "payment required",
    "out of credits",
    "billing",
)


def _looks_like_quota(body_text: str) -> bool:
    lowered = body_text.lower()
    return any(marker in lowered for marker in _QUOTA_MARKERS)


def classify_http_status(
    status: int,
    body_text: Optional[str] = None,
) -> Tuple[VoiceErrorClassification, bool]:
    """Map HTTP status (+ optional quota body markers) to a classification.

    ``body_text`` is used only for quota marker detection and is never
    incorporated into returned messages by this helper.
    """
    # A few providers report exhausted credit as 400/403/429. The marker is
    # used for classification only and never copied into an error message.
    if status != 401 and body_text and _looks_like_quota(body_text):
        return VoiceErrorClassification.QUOTA, False
    if status in (401, 403):
        return VoiceErrorClassification.AUTH, False
    if status == 402:
        return VoiceErrorClassification.QUOTA, False
    if status == 429:
        return VoiceErrorClassification.RATE_LIMIT, True
    if status in (400, 422):
        return VoiceErrorClassification.BAD_REQUEST, False
    if status >= 500:
        return VoiceErrorClassification.UPSTREAM, True
    if status >= 400:
        return VoiceErrorClassification.BAD_REQUEST, False
    return VoiceErrorClassification.UPSTREAM, True


def format_voice_error_message(
    provider: str,
    classification: VoiceErrorClassification,
    status: Optional[int] = None,
    detail: Optional[str] = None,
) -> str:
    """Format a safe error message (never include credentials/bodies)."""
    parts = [f"{provider} synthesis failed", f"classification={classification.value}"]
    if status is not None:
        parts.append(f"status={status}")
    if detail:
        parts.append(_scrub_secrets(detail))
    return ": ".join(parts)


def _scrub_secrets(text: str) -> str:
    text = re.sub(r"Bearer\s+\S+", "Bearer [redacted]", text, flags=re.IGNORECASE)
    text = re.sub(r"sk-[A-Za-z0-9_-]+", "[redacted]", text)
    return text


def sha256_hex(data: BytesLike) -> str:
    return hashlib.sha256(bytes(data)).hexdigest()


def synthesis_cache_key(
    *,
    provider: str,
    model: str,
    voice_id: str,
    text: str,
    format: str,
    config: Mapping[str, Any],
) -> str:
    """Content-addressed cache key binding provider/model/voice/text/config."""
    stable = {
        "provider": provider,
        "model": model,
        "voice_id": voice_id,
        "text": text,
        "format": format,
        "config": _sort_keys(dict(config)),
    }
    payload = json.dumps(stable, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _sort_keys(value: Any) -> Any:
    if isinstance(value, list):
        return [_sort_keys(v) for v in value]
    if isinstance(value, dict):
        return {k: _sort_keys(value[k]) for k in sorted(value.keys())}
    return value


def estimate_word_timings(
    text: str,
    duration_ms: float,
    *,
    provenance: TimingProvenance = TimingProvenance.ESTIMATED,
) -> List[WordTiming]:
    """Deterministic approximate word timings across a true audio duration."""
    words = [w for w in text.split() if w]
    if not words or duration_ms <= 0:
        return []
    weights = [max(0.5, len(w) / 5.0) for w in words]
    total = sum(weights)
    cursor = 0.0
    timings: List[WordTiming] = []
    for i, word in enumerate(words):
        share = (weights[i] / total) * duration_ms
        start_ms = int(round(cursor))
        if i == len(words) - 1:
            end_ms = int(round(duration_ms))
        else:
            end_ms = int(round(cursor + share))
        cursor += share
        timings.append(
            WordTiming(
                word=word,
                start_ms=start_ms,
                end_ms=end_ms,
                provenance=provenance,
            )
        )
    return timings


class AudioAssetCache:
    """Content-addressed audio cache with atomic writes where practical."""

    def __init__(self, out_dir: Union[str, Path]):
        self.out_dir = Path(out_dir).resolve()
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: str, fmt: str) -> Path:
        return (self.out_dir / f"{key}.{fmt}").resolve()

    def has(self, key: str, fmt: str) -> bool:
        return self.path_for(key, fmt).is_file()

    def read(self, key: str, fmt: str) -> Optional[bytes]:
        path = self.path_for(key, fmt)
        if not path.is_file():
            return None
        return path.read_bytes()

    def write(self, key: str, fmt: str, data: bytes) -> Path:
        final_path = self.path_for(key, fmt)
        final_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_name = f".{key}.{fmt}.{secrets.token_hex(8)}.tmp"
        tmp_path = final_path.parent / tmp_name
        try:
            with open(tmp_path, "wb") as fh:
                fh.write(data)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            os.replace(tmp_path, final_path)
        except Exception:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise
        return final_path


@runtime_checkable
class TTSSynthesizer(Protocol):
    """Minimal provider-neutral synthesis protocol.

    Existing ElevenLabs code does not need to implement this; new providers
    (Fish) do. Callers that want multi-provider selection can depend on this
    boundary without importing ElevenLabs types.
    """

    provider: str

    def synthesize(
        self,
        text: str,
        voice_id: str,
        *,
        aborted: bool = False,
    ) -> ProviderSynthesisResult:
        """Synthesize ``text`` with ``voice_id``; return asset + metadata."""
        ...

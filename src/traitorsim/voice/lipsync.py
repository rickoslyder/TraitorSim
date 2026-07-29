"""Provider-neutral post-TTS lip-sync alignment via Rhubarb Lip Sync.

This is a postprocessor over already-rendered public dialogue WAV assets.
It does not claim provider-supplied timestamps (Fish has none). Simulation
and game logic remain authoritative and unchanged.

UE consumer contract
--------------------
Sidecar JSON is secret-free and carries canonical Rhubarb mouth shapes
(A–H, X) plus Preston Blair aliases. Unreal should map these canonical
visemes through a project DataTable / control-rig profile — this module
does **not** invent MetaHuman curve names.

Rhubarb recognizer language limitation
--------------------------------------
- ``pocketSphinx``: English dialogue (default for ``language`` starting with
  ``en``).
- ``phonetic``: non-English (and when English ASR is unsuitable).

Dialogue is passed to Rhubarb only via an in-memory memfd path
(``/proc/self/fd/<n>``) with ``pass_fds``; plaintext is never written to a
durable dialog file. Unsupported platforms fail closed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from .tts_boundary import TimingProvenance, sha256_hex
from .wav_utils import WavInfo, parse_wav

logger = logging.getLogger(__name__)

LIPSYNC_SCHEMA_VERSION = "1.0.0"
ALIGNER_NAME = "rhubarb"
# Documented absolute tolerance when comparing Rhubarb metadata.duration and
# final cue ends against measured normalized-audio duration.
DURATION_TOLERANCE_MS = 50
RHUBARB_MOUTH_VALUES = frozenset("ABCDEFGHX")

# Canonical Rhubarb shape -> standard Preston Blair mouth-shape alias.
# UE maps these through a project DataTable; do not invent MetaHuman curves.
PRESTON_BLAIR_ALIASES: Mapping[str, str] = {
    "A": "MBP",
    "B": "etc",  # slightly open / consonants
    "C": "E",
    "D": "AI",
    "E": "O",
    "F": "U",
    "G": "FV",
    "H": "L",
    "X": "rest",
}

_SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9._-]+")


class LipSyncError(Exception):
    """Typed lip-sync failure. Messages must never include dialogue or secrets."""


@dataclass(frozen=True)
class MouthCue:
    """One mouth shape interval in milliseconds."""

    start_ms: int
    end_ms: int
    value: str  # Rhubarb A–H / X

    @property
    def preston_blair(self) -> str:
        return PRESTON_BLAIR_ALIASES[self.value]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "value": self.value,
            "preston_blair": self.preston_blair,
        }


@dataclass(frozen=True)
class NormalizedAudioInfo:
    """Descriptor for a normalized alignment WAV."""

    path: str
    sha256: str
    duration_ms: int
    duration_s: float
    byte_length: int
    sample_rate: int
    channels: int
    bits_per_sample: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "duration_ms": self.duration_ms,
            "duration_s": self.duration_s,
            "byte_length": self.byte_length,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "bits_per_sample": self.bits_per_sample,
        }


@dataclass(frozen=True)
class LipSyncSidecar:
    """Secret-free UE-consumable lip-sync sidecar."""

    schema_version: str
    source_index: int
    speaker_id: str
    language: str
    source_audio_path: str
    source_audio_sha256: str
    source_audio_duration_ms: int
    normalized_audio_path: str
    normalized_audio_sha256: str
    normalized_audio_duration_ms: int
    aligner_name: str
    aligner_version: str
    recognizer: str
    text_sha256: str
    mouth_cues: Sequence[MouthCue]
    timing_provenance: str = TimingProvenance.AUDIO_ALIGNED.value
    sidecar_path: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "schema_version": self.schema_version,
            "source_index": self.source_index,
            "speaker_id": self.speaker_id,
            "language": self.language,
            "source_audio": {
                "path": self.source_audio_path,
                "sha256": self.source_audio_sha256,
                "duration_ms": self.source_audio_duration_ms,
            },
            "normalized_audio": {
                "path": self.normalized_audio_path,
                "sha256": self.normalized_audio_sha256,
                "duration_ms": self.normalized_audio_duration_ms,
            },
            "aligner": {
                "name": self.aligner_name,
                "version": self.aligner_version,
                "recognizer": self.recognizer,
            },
            "timing_provenance": self.timing_provenance,
            "text_sha256": self.text_sha256,
            "mouth_cues": [c.to_dict() for c in self.mouth_cues],
        }
        if self.extra:
            payload["extra"] = dict(self.extra)
        return payload


def _safe_token(value: str, *, fallback: str = "item") -> str:
    cleaned = _SAFE_TOKEN_RE.sub("_", (value or "").strip())
    cleaned = cleaned.strip("._") or fallback
    # Collapse path-like segments.
    cleaned = cleaned.replace("..", "_").replace("/", "_").replace("\\", "_")
    return cleaned[:64]


def _write_u16_le(n: int) -> bytes:
    return int(n).to_bytes(2, "little", signed=False)


def _write_u32_le(n: int) -> bytes:
    return int(n).to_bytes(4, "little", signed=False)


def _extract_pcm_frames(buf: bytes, info: WavInfo) -> bytes:
    """Extract PCM payload bytes using the same chunk walk as parse_wav."""
    offset = 12
    while offset + 8 <= len(buf):
        chunk_id = buf[offset : offset + 4]
        declared_size = int.from_bytes(buf[offset + 4 : offset + 8], "little")
        data_start = offset + 8
        streaming_data = (
            chunk_id == b"data"
            and declared_size >= 0xFFFF0000
            and data_start + declared_size > len(buf)
        )
        size = len(buf) - data_start if streaming_data else declared_size
        if data_start + size > len(buf):
            raise LipSyncError("WAV chunk overruns buffer during PCM extract")
        if chunk_id == b"data":
            return buf[data_start : data_start + size]
        offset = data_start + size + (size % 2)
    raise LipSyncError("WAV missing data chunk during PCM extract")


def _pcm_s16le_mono_frames(
    pcm: bytes,
    *,
    channels: int,
    bits_per_sample: int,
    sample_rate: int,
    target_rate: int = 44100,
) -> bytes:
    """Convert PCM to mono S16LE at target_rate (pure Python)."""
    if bits_per_sample not in (8, 16, 24, 32):
        raise LipSyncError(
            f"unsupported PCM bits_per_sample={bits_per_sample} for normalization"
        )
    if channels <= 0:
        raise LipSyncError("invalid channel count")
    bytes_per_sample = bits_per_sample // 8
    frame_size = channels * bytes_per_sample
    if frame_size <= 0 or len(pcm) % frame_size != 0:
        raise LipSyncError("PCM payload length is not a whole number of frames")
    n_frames = len(pcm) // frame_size

    # Decode to mono float in [-1, 1].
    mono: List[float] = []
    for i in range(n_frames):
        base = i * frame_size
        acc = 0.0
        for ch in range(channels):
            off = base + ch * bytes_per_sample
            chunk = pcm[off : off + bytes_per_sample]
            if bits_per_sample == 8:
                # unsigned 8-bit PCM
                sample = (chunk[0] - 128) / 128.0
            elif bits_per_sample == 16:
                sample = int.from_bytes(chunk, "little", signed=True) / 32768.0
            elif bits_per_sample == 24:
                raw = int.from_bytes(chunk, "little", signed=False)
                if raw & 0x800000:
                    raw -= 0x1000000
                sample = raw / 8388608.0
            else:  # 32-bit PCM int
                sample = int.from_bytes(chunk, "little", signed=True) / 2147483648.0
            acc += sample
        mono.append(acc / channels)

    if sample_rate != target_rate:
        if sample_rate <= 0 or target_rate <= 0:
            raise LipSyncError("invalid sample rate for resample")
        # Linear resample.
        duration = n_frames / float(sample_rate)
        out_frames = max(1, int(round(duration * target_rate)))
        if n_frames == 1:
            mono_out = mono * out_frames
        else:
            mono_out = []
            for j in range(out_frames):
                src_pos = j * (n_frames - 1) / max(1, out_frames - 1)
                i0 = int(src_pos)
                i1 = min(i0 + 1, n_frames - 1)
                frac = src_pos - i0
                mono_out.append(mono[i0] * (1.0 - frac) + mono[i1] * frac)
        mono = mono_out

    out = bytearray(len(mono) * 2)
    for i, sample in enumerate(mono):
        clamped = max(-1.0, min(1.0, sample))
        val = int(round(clamped * 32767.0))
        if val > 32767:
            val = 32767
        if val < -32768:
            val = -32768
        out[i * 2 : i * 2 + 2] = int(val).to_bytes(2, "little", signed=True)
    return bytes(out)


def _build_pcm_s16le_wav(pcm_s16le_mono: bytes, *, sample_rate: int = 44100) -> bytes:
    data_byte_length = len(pcm_s16le_mono)
    channels = 1
    bits_per_sample = 16
    byte_rate = sample_rate * channels * (bits_per_sample // 8)
    block_align = channels * (bits_per_sample // 8)
    header = bytearray(44)
    header[0:4] = b"RIFF"
    header[4:8] = _write_u32_le(36 + data_byte_length)
    header[8:12] = b"WAVE"
    header[12:16] = b"fmt "
    header[16:20] = _write_u32_le(16)
    header[20:22] = _write_u16_le(1)  # PCM
    header[22:24] = _write_u16_le(channels)
    header[24:28] = _write_u32_le(sample_rate)
    header[28:32] = _write_u32_le(byte_rate)
    header[32:34] = _write_u16_le(block_align)
    header[34:36] = _write_u16_le(bits_per_sample)
    header[36:40] = b"data"
    header[40:44] = _write_u32_le(data_byte_length)
    return bytes(header) + pcm_s16le_mono


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".{path.name}.{secrets.token_hex(8)}.tmp"
    tmp_path = path.parent / tmp_name
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def normalize_wav_for_alignment(
    source_path: Union[str, Path],
    dest_path: Union[str, Path],
    *,
    target_sample_rate: int = 44100,
) -> NormalizedAudioInfo:
    """Normalize a WAV to immutable PCM S16LE/mono/target_rate without mutating source.

    Repairs Fish streaming-sentinel RIFF/data lengths. Ordinary valid PCM WAVs
    also work. Malformed/truncated/non-PCM input fails closed.
    """
    src = Path(source_path)
    dest = Path(dest_path)
    try:
        raw = src.read_bytes()
    except OSError as exc:
        raise LipSyncError("failed to read source audio") from exc

    try:
        info = parse_wav(raw)
    except ValueError as exc:
        raise LipSyncError(f"invalid source WAV: {exc}") from exc

    try:
        pcm = _extract_pcm_frames(raw, info)
        mono_pcm = _pcm_s16le_mono_frames(
            pcm,
            channels=info.channels,
            bits_per_sample=info.bits_per_sample,
            sample_rate=info.sample_rate,
            target_rate=target_sample_rate,
        )
        normalized = _build_pcm_s16le_wav(mono_pcm, sample_rate=target_sample_rate)
        # Validate output before publish.
        out_info = parse_wav(normalized)
    except LipSyncError:
        raise
    except ValueError as exc:
        raise LipSyncError(f"normalized WAV failed validation: {exc}") from exc
    except Exception as exc:
        raise LipSyncError("WAV normalization failed") from exc

    if out_info.sample_rate != target_sample_rate:
        raise LipSyncError("normalized sample_rate mismatch")
    if out_info.channels != 1 or out_info.bits_per_sample != 16:
        raise LipSyncError("normalized WAV is not mono S16LE")

    # Ordinary lengths required (no streaming sentinels).
    if int.from_bytes(normalized[4:8], "little") != len(normalized) - 8:
        raise LipSyncError("normalized RIFF size is incorrect")
    if int.from_bytes(normalized[40:44], "little") != out_info.data_byte_length:
        raise LipSyncError("normalized data chunk size is incorrect")

    _atomic_write_bytes(dest, normalized)
    written = dest.read_bytes()
    digest = sha256_hex(written)
    if digest != sha256_hex(normalized):
        raise LipSyncError("normalized audio hash mismatch after write")

    duration_ms = int(round(out_info.duration_ms))
    return NormalizedAudioInfo(
        path=str(dest.resolve()),
        sha256=digest,
        duration_ms=duration_ms,
        duration_s=round(out_info.duration_s, 6),
        byte_length=len(written),
        sample_rate=out_info.sample_rate,
        channels=out_info.channels,
        bits_per_sample=out_info.bits_per_sample,
    )


def _seconds_to_ms(value: float) -> int:
    return int(round(float(value) * 1000.0))


def validate_rhubarb_output(
    payload: Mapping[str, Any],
    *,
    audio_duration_ms: int,
    tolerance_ms: int = DURATION_TOLERANCE_MS,
) -> List[MouthCue]:
    """Validate Rhubarb JSON and return ordered millisecond cues.

    Rejects malformed/adversarial shapes. Does not log dialogue.
    """
    if not isinstance(payload, Mapping):
        raise LipSyncError("Rhubarb output is not a JSON object")
    metadata = payload.get("metadata")
    if not isinstance(metadata, Mapping):
        raise LipSyncError("Rhubarb output missing metadata")
    if "duration" not in metadata:
        raise LipSyncError("Rhubarb metadata missing duration")
    try:
        duration_s = float(metadata["duration"])
    except (TypeError, ValueError) as exc:
        raise LipSyncError("Rhubarb duration is not a number") from exc
    if not (duration_s >= 0) or duration_s != duration_s:  # NaN check
        raise LipSyncError("Rhubarb duration is not finite/nonnegative")
    # Reject inf.
    if duration_s == float("inf"):
        raise LipSyncError("Rhubarb duration is not finite")

    duration_ms = _seconds_to_ms(duration_s)
    if abs(duration_ms - int(audio_duration_ms)) > int(tolerance_ms):
        raise LipSyncError(
            "Rhubarb duration diverges from audio duration beyond tolerance"
        )

    raw_cues = payload.get("mouthCues")
    if not isinstance(raw_cues, list):
        raise LipSyncError("Rhubarb mouthCues missing or not a list")
    if audio_duration_ms > 0 and len(raw_cues) == 0:
        raise LipSyncError("Rhubarb returned empty mouthCues for nonempty audio")

    cues: List[MouthCue] = []
    prev_end: Optional[int] = None
    for item in raw_cues:
        if not isinstance(item, Mapping):
            raise LipSyncError("Rhubarb mouth cue is not an object")
        try:
            start_s = float(item["start"])
            end_s = float(item["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise LipSyncError("Rhubarb cue start/end missing or non-numeric") from exc
        if start_s != start_s or end_s != end_s:
            raise LipSyncError("Rhubarb cue start/end not finite")
        if start_s == float("inf") or end_s == float("inf") or start_s < 0 or end_s < 0:
            raise LipSyncError("Rhubarb cue start/end not finite/nonnegative")
        value = item.get("value")
        if not isinstance(value, str) or value not in RHUBARB_MOUTH_VALUES:
            raise LipSyncError("Rhubarb cue value outside A-H/X")
        start_ms = _seconds_to_ms(start_s)
        end_ms = _seconds_to_ms(end_s)
        if not (start_ms < end_ms):
            raise LipSyncError("Rhubarb cue start must be < end")
        if prev_end is not None and start_ms < prev_end:
            raise LipSyncError("Rhubarb cues overlap or are unordered")
        # Allow exact abutment (start == prev_end).
        if prev_end is not None and start_ms < prev_end:
            raise LipSyncError("Rhubarb cues overlap")
        cues.append(MouthCue(start_ms=start_ms, end_ms=end_ms, value=value))
        prev_end = end_ms

    if cues:
        final_end = cues[-1].end_ms
        if abs(final_end - int(audio_duration_ms)) > int(tolerance_ms):
            raise LipSyncError(
                "final Rhubarb cue diverges from audio duration beyond tolerance"
            )

    return cues


def _memfd_create(name: str) -> int:
    """Create an anonymous memfd; fail closed if unsupported."""
    if sys.platform != "linux":
        raise LipSyncError(
            "dialog memfd requires Linux; refusing to persist dialogue on this platform"
        )
    if hasattr(os, "memfd_create"):
        # Prefer stdlib when present.
        flags = getattr(os, "MFD_CLOEXEC", 1)
        return os.memfd_create(name, flags)  # type: ignore[attr-defined]
    # Python builds without os.memfd_create (observed on some 3.11 images).
    import ctypes
    import ctypes.util

    libc_name = ctypes.util.find_library("c")
    if not libc_name:
        raise LipSyncError("memfd_create unavailable (no libc)")
    libc = ctypes.CDLL(libc_name, use_errno=True)
    MFD_CLOEXEC = 1
    libc.memfd_create.argtypes = [ctypes.c_char_p, ctypes.c_uint]
    libc.memfd_create.restype = ctypes.c_int
    fd = libc.memfd_create(name.encode("utf-8"), MFD_CLOEXEC)
    if fd < 0:
        err = ctypes.get_errno()
        raise LipSyncError(f"memfd_create failed errno={err}")
    return fd


def recognizer_for_language(language: str) -> str:
    lang = (language or "en").strip().lower()
    if lang.startswith("en"):
        return "pocketSphinx"
    return "phonetic"


def _probe_rhubarb_version(executable: Path, *, timeout_s: float) -> str:
    try:
        proc = subprocess.run(
            [str(executable), "--version"],
            capture_output=True,
            text=True,
            timeout=min(10.0, max(1.0, timeout_s)),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    match = re.search(r"(\d+\.\d+\.\d+)", text)
    if match:
        return match.group(1)
    # Fake binaries may not implement --version.
    return "unknown"


class RhubarbAligner:
    """Invoke Rhubarb Lip Sync and emit a validated UE sidecar."""

    def __init__(
        self,
        *,
        executable: Union[str, Path],
        timeout_s: float = 120.0,
    ):
        self.executable = Path(executable)
        self.timeout_s = float(timeout_s)
        if self.timeout_s <= 0:
            raise ValueError("timeout_s must be positive")

    def align(
        self,
        *,
        audio_path: Union[str, Path],
        dialogue: str,
        language: str,
        speaker_id: str,
        source_index: int,
        out_dir: Union[str, Path],
    ) -> LipSyncSidecar:
        if dialogue is None:
            raise LipSyncError("dialogue is required")
        # Allow empty dialogue only for empty audio edge cases; still hash it.
        text = dialogue
        text_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()

        src = Path(audio_path).resolve()
        if not src.is_file():
            raise LipSyncError("source audio path is not a file")

        if not self.executable.exists():
            raise LipSyncError(
                "Rhubarb aligner executable not found (set RHUBARB_BIN / --rhubarb-bin)"
            )
        if not os.access(self.executable, os.X_OK):
            # Still try — some FS report oddly; subprocess will fail closed.
            pass

        out_root = Path(out_dir).resolve()
        out_root.mkdir(parents=True, exist_ok=True)

        token = _safe_token(speaker_id, fallback="speaker")
        idx = int(source_index)
        base = f"{idx:04d}_{token}"
        norm_path = (out_root / f"{base}.norm.wav").resolve()
        side_path = (out_root / f"{base}.lipsync.json").resolve()
        # Confinement: resolved paths must stay under out_root.
        if out_root not in norm_path.parents and norm_path.parent != out_root:
            raise LipSyncError("normalized path escaped output directory")
        if out_root not in side_path.parents and side_path.parent != out_root:
            raise LipSyncError("sidecar path escaped output directory")

        try:
            source_raw = src.read_bytes()
            source_info = parse_wav(source_raw)
        except ValueError as exc:
            raise LipSyncError(f"invalid source WAV: {exc}") from exc
        except OSError as exc:
            raise LipSyncError("failed to read source audio") from exc
        source_sha = sha256_hex(source_raw)
        source_duration_ms = int(round(source_info.duration_ms))

        norm = normalize_wav_for_alignment(src, norm_path)

        recognizer = recognizer_for_language(language)
        version = _probe_rhubarb_version(self.executable, timeout_s=self.timeout_s)

        # Temporary JSON path inside out_root; published only after validation.
        tmp_json = out_root / f".{base}.rhubarb.{secrets.token_hex(6)}.json.tmp"

        dialog_fd: Optional[int] = None
        try:
            dialog_fd = _memfd_create("rhubarb-dialog")
            encoded = text.encode("utf-8")
            # Write full dialog into memfd.
            view = memoryview(encoded)
            while view:
                written = os.write(dialog_fd, view)
                view = view[written:]
            os.lseek(dialog_fd, 0, os.SEEK_SET)
            dialog_path = f"/proc/self/fd/{dialog_fd}"

            argv = [
                str(self.executable.resolve()),
                "--recognizer",
                recognizer,
                "--exportFormat",
                "json",
                "--extendedShapes",
                "GHX",
                "--dialogFile",
                dialog_path,
                "--output",
                str(tmp_json),
                "--quiet",
                str(norm_path),
            ]
            # Never put dialogue text into argv (path is memfd only).
            try:
                proc = subprocess.run(
                    argv,
                    capture_output=True,
                    timeout=self.timeout_s,
                    check=False,
                    pass_fds=(dialog_fd,),
                    close_fds=True,
                )
            except subprocess.TimeoutExpired as exc:
                raise LipSyncError("Rhubarb alignment timed out") from exc
            except OSError as exc:
                raise LipSyncError("failed to execute Rhubarb aligner") from exc

            if proc.returncode != 0:
                raise LipSyncError(
                    f"Rhubarb aligner failed with exit code {proc.returncode}"
                )
            if not tmp_json.is_file():
                raise LipSyncError("Rhubarb did not write output JSON")

            try:
                raw_json = tmp_json.read_text(encoding="utf-8")
                payload = json.loads(raw_json)
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise LipSyncError("Rhubarb output JSON is unreadable/invalid") from exc

            cues = validate_rhubarb_output(payload, audio_duration_ms=norm.duration_ms)

            sidecar = LipSyncSidecar(
                schema_version=LIPSYNC_SCHEMA_VERSION,
                source_index=idx,
                speaker_id=speaker_id,
                language=language,
                source_audio_path=str(src),
                source_audio_sha256=source_sha,
                source_audio_duration_ms=source_duration_ms,
                normalized_audio_path=norm.path,
                normalized_audio_sha256=norm.sha256,
                normalized_audio_duration_ms=norm.duration_ms,
                aligner_name=ALIGNER_NAME,
                aligner_version=version,
                recognizer=recognizer,
                text_sha256=text_sha,
                mouth_cues=cues,
                timing_provenance=TimingProvenance.AUDIO_ALIGNED.value,
                sidecar_path=str(side_path),
            )
            # Publish only after full validation. Paths serialized into the
            # sidecar are relative to the sidecar directory so the artifact
            # package can move from Linux generation to the Unreal host.
            payload = sidecar.to_dict()
            payload["path_base"] = "sidecar_dir"
            payload["source_audio"]["path"] = Path(
                os.path.relpath(src, side_path.parent)
            ).as_posix()
            payload["normalized_audio"]["path"] = Path(
                os.path.relpath(norm_path, side_path.parent)
            ).as_posix()
            dumped = json.dumps(payload, indent=2, sort_keys=True) + "\n"
            if text and text in dumped:
                raise LipSyncError("refusing to publish sidecar containing dialogue")
            _atomic_write_text(side_path, dumped)
            return sidecar
        finally:
            if dialog_fd is not None:
                try:
                    os.close(dialog_fd)
                except OSError:
                    pass
            try:
                if tmp_json.exists():
                    tmp_json.unlink()
            except OSError:
                pass


def load_fish_eval_voices() -> Dict[str, Any]:
    """Load the committed public evaluation-voice registry (not production defaults)."""
    path = Path(__file__).resolve().parent / "fish_eval_voices.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise LipSyncError("fish eval voices registry missing") from exc
    except json.JSONDecodeError as exc:
        raise LipSyncError("fish eval voices registry is invalid JSON") from exc
    if not isinstance(data, dict):
        raise LipSyncError("fish eval voices registry must be an object")
    return data


def resolve_rhubarb_bin(
    explicit: Optional[str] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """Resolve Rhubarb binary from explicit arg or RHUBARB_BIN. No hardcoded path."""
    if explicit and str(explicit).strip():
        return str(explicit).strip()
    environ = env if env is not None else os.environ
    value = (environ.get("RHUBARB_BIN") or "").strip()
    return value or None

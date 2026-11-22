"""Minimal RIFF/WAVE helpers for true duration and in-memory fixtures.

Duration is derived from fmt + data chunks, never from text length estimates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

BytesLike = Union[bytes, bytearray, memoryview]


@dataclass(frozen=True)
class WavInfo:
    """Structural info for a PCM WAV buffer."""

    sample_rate: int
    channels: int
    bits_per_sample: int
    data_byte_length: int
    duration_ms: float
    duration_s: float


def _read_u32_le(buf: bytes, offset: int) -> int:
    return int.from_bytes(buf[offset : offset + 4], "little", signed=False)


def _read_u16_le(buf: bytes, offset: int) -> int:
    return int.from_bytes(buf[offset : offset + 2], "little", signed=False)


def parse_wav(data: BytesLike) -> WavInfo:
    """Parse a PCM WAV and return structural info including true duration.

    Raises:
        ValueError: if the buffer is empty, malformed, non-WAV, or non-PCM.
    """
    buf = bytes(data)
    if len(buf) < 44:
        raise ValueError("WAV too short to contain a RIFF header")
    if buf[0:4] != b"RIFF" or buf[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE container")

    offset = 12
    sample_rate = 0
    channels = 0
    bits_per_sample = 0
    data_byte_length = 0
    saw_fmt = False
    saw_data = False

    while offset + 8 <= len(buf):
        chunk_id = buf[offset : offset + 4]
        declared_size = _read_u32_le(buf, offset + 4)
        data_start = offset + 8
        # Fish streams WAV before the final length is known. Its live HTTP
        # responses use a near-U32-max data size (currently 0xffffff00), a
        # common streaming-WAV sentinel. Admit it only for the terminal data
        # chunk and derive the true length from the completed response body.
        streaming_data = (
            chunk_id == b"data"
            and declared_size >= 0xFFFF0000
            and data_start + declared_size > len(buf)
        )
        size = len(buf) - data_start if streaming_data else declared_size
        if data_start + size > len(buf):
            raise ValueError(f"WAV chunk {chunk_id!r} overruns buffer")

        if chunk_id == b"fmt ":
            if size < 16:
                raise ValueError("fmt chunk too small")
            audio_format = _read_u16_le(buf, data_start)
            if audio_format != 1:
                raise ValueError(
                    f"unsupported WAV audio format {audio_format} (need PCM=1)"
                )
            channels = _read_u16_le(buf, data_start + 2)
            sample_rate = _read_u32_le(buf, data_start + 4)
            bits_per_sample = _read_u16_le(buf, data_start + 14)
            saw_fmt = True
        elif chunk_id == b"data":
            data_byte_length = size
            saw_data = True
            if streaming_data:
                break

        # Chunks are word-aligned.
        offset = data_start + size + (size % 2)

    if not saw_fmt:
        raise ValueError("WAV missing fmt chunk")
    if not saw_data:
        raise ValueError("WAV missing data chunk")
    if sample_rate <= 0 or channels <= 0 or bits_per_sample <= 0:
        raise ValueError("WAV fmt has invalid rate/channels/bits")
    if data_byte_length <= 0:
        raise ValueError("WAV data chunk is empty")

    bytes_per_frame = channels * (bits_per_sample // 8)
    if bits_per_sample % 8 != 0 or bytes_per_frame <= 0:
        raise ValueError("WAV bits/channels produce non-integer frame size")
    frames = data_byte_length / bytes_per_frame
    duration_s = frames / sample_rate
    duration_ms = duration_s * 1000.0
    return WavInfo(
        sample_rate=sample_rate,
        channels=channels,
        bits_per_sample=bits_per_sample,
        data_byte_length=data_byte_length,
        duration_ms=duration_ms,
        duration_s=duration_s,
    )


def build_silent_wav(
    *,
    duration_ms: float,
    sample_rate: int = 44100,
    channels: int = 1,
    bits_per_sample: int = 16,
) -> bytes:
    """Build a minimal mono/stereo PCM WAV of silence (test fixtures only)."""
    if bits_per_sample % 8 != 0:
        raise ValueError("bits_per_sample must be a multiple of 8")
    frames = max(1, int(round((duration_ms / 1000.0) * sample_rate)))
    bytes_per_sample = bits_per_sample // 8
    data_byte_length = frames * channels * bytes_per_sample
    byte_rate = sample_rate * channels * bytes_per_sample
    block_align = channels * bytes_per_sample

    header = bytearray(44)
    header[0:4] = b"RIFF"
    header[4:8] = (36 + data_byte_length).to_bytes(4, "little")
    header[8:12] = b"WAVE"
    header[12:16] = b"fmt "
    header[16:20] = (16).to_bytes(4, "little")
    header[20:22] = (1).to_bytes(2, "little")  # PCM
    header[22:24] = channels.to_bytes(2, "little")
    header[24:28] = sample_rate.to_bytes(4, "little")
    header[28:32] = byte_rate.to_bytes(4, "little")
    header[32:34] = block_align.to_bytes(2, "little")
    header[34:36] = bits_per_sample.to_bytes(2, "little")
    header[36:40] = b"data"
    header[40:44] = data_byte_length.to_bytes(4, "little")
    return bytes(header) + (b"\x00" * data_byte_length)

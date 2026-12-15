"""Replay mono, 16 kHz, signed 16-bit little-endian PCM without an audio device."""

from collections.abc import Callable

FRAME_BYTES = 320 * 2  # 20 ms at 16 kHz, two bytes per sample


def replay(pcm: bytes, receive: Callable[[bytes], None]) -> None:
    """Deliver frames synchronously, preserving a short final frame."""
    if len(pcm) % 2:
        raise ValueError("Incomplete 16-bit sample")
    for start in range(0, len(pcm), FRAME_BYTES):
        receive(pcm[start : start + FRAME_BYTES])

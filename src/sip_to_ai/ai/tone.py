"""Zero-key ToneProvider that streams a continuous 440 Hz sine wave."""

from __future__ import annotations

import array
import asyncio
import math
import sys
from collections.abc import AsyncIterator

from .base import AudioChunk, ProviderEvent, SessionConfig

_NEED_BYTESWAP = sys.byteorder != "little"


class ToneProvider:
    """Generates a 440 Hz PCM16 sine wave in 20 ms frames for audio path testing."""

    def __init__(
        self,
        frequency_hz: float = 440.0,
        sample_rate: int = 8000,
        amplitude: int = 12000,
        frame_ms: int = 20,
    ) -> None:
        self.frequency_hz = frequency_hz
        self.sample_rate = sample_rate
        self.amplitude = amplitude
        self.frame_ms = frame_ms
        self._samples_per_frame = max(1, (sample_rate * frame_ms) // 1000)
        self._closed = False
        self._sample_index = 0

    async def connect(self, session_config: SessionConfig) -> None:
        self._closed = False
        self._sample_index = 0

    async def send_audio(self, pcm16_bytes: bytes, sample_rate: int) -> None:
        # Tone generator ignores inbound caller audio.
        return

    def _next_frame_bytes(self) -> bytes:
        n = self._samples_per_frame
        start = self._sample_index
        omega = 2.0 * math.pi * self.frequency_hz / self.sample_rate
        amp = self.amplitude
        samples = array.array(
            "h",
            (int(round(amp * math.sin(omega * (start + i)))) for i in range(n)),
        )
        self._sample_index = start + n
        if _NEED_BYTESWAP:
            samples.byteswap()
        return samples.tobytes()

    async def receive_events(self) -> AsyncIterator[ProviderEvent]:
        frame_interval = self.frame_ms / 1000.0
        while not self._closed:
            yield AudioChunk(pcm16=self._next_frame_bytes(), sample_rate=self.sample_rate)
            await asyncio.sleep(frame_interval)

    async def close(self) -> None:
        self._closed = True

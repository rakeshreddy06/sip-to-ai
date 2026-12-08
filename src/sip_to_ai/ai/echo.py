"""Zero-key EchoProvider that loops caller PCM16 audio straight back."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from .base import AudioChunk, ProviderEvent, SessionConfig

_SENTINEL = object()


class EchoProvider:
    """Loops inbound caller PCM16 audio back as AudioChunk events."""

    def __init__(self, max_queue: int = 256) -> None:
        self._queue: asyncio.Queue[ProviderEvent | object] = asyncio.Queue(maxsize=max_queue)
        self._closed = False
        self._connected = False

    async def connect(self, session_config: SessionConfig) -> None:
        self._closed = False
        self._connected = True

    async def send_audio(self, pcm16_bytes: bytes, sample_rate: int) -> None:
        if self._closed or not self._connected or not pcm16_bytes:
            return
        chunk = AudioChunk(pcm16=pcm16_bytes, sample_rate=sample_rate)
        if self._queue.full():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        await self._queue.put(chunk)

    async def receive_events(self) -> AsyncIterator[ProviderEvent]:
        while True:
            item = await self._queue.get()
            if item is _SENTINEL:
                break
            yield item  # type: ignore[misc]

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._connected = False
        while self._queue.full():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        await self._queue.put(_SENTINEL)

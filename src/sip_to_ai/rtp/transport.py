"""Full-duplex asyncio UDP RTP transport with strict 20 ms outbound pacing."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable

from .codec import ULAW_SILENCE, pcm16_to_ulaw, resample_pcm16, ulaw_to_pcm16
from .packet import PT_PCMU, pack_rtp_packet, parse_rtp_packet

logger = logging.getLogger(__name__)

PCMU_SAMPLE_RATE = 8000
FRAME_DURATION_S = 0.020  # 20 ms
PCMU_FRAME_BYTES = 160  # 8000 Hz * 0.020 s * 1 byte/sample

InboundAudioCallback = Callable[[bytes, int], Awaitable[None] | None]


class _RTPDatagramProtocol(asyncio.DatagramProtocol):
    def __init__(self, rtp_transport: RTPTransport) -> None:
        self._rtp = rtp_transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self._rtp._on_datagram(data, addr)

    def error_received(self, exc: Exception) -> None:
        logger.debug("RTP UDP transport error: %s", exc)


class RTPTransport:
    """Full-duplex UDP RTP media stream for a single call.

    - Decodes inbound PCMU (PT 0) packets into 8 kHz signed 16-bit PCM.
    - Paces outbound audio strictly at 20 ms intervals (160 bytes PCMU / packet).
    - Supports immediate ``flush_outbound()`` for barge-in interruption.
    """

    def __init__(
        self,
        local_host: str,
        local_port: int,
        remote_addr: tuple[str, int],
        *,
        on_audio: InboundAudioCallback | None = None,
        symmetric_rtp: bool = True,
        ssrc: int | None = None,
    ) -> None:
        self.local_host = local_host
        self.local_port = local_port
        self.remote_addr = remote_addr
        self.on_audio = on_audio
        self.symmetric_rtp = symmetric_rtp

        self._ssrc = secrets.randbits(32) if ssrc is None else (ssrc & 0xFFFFFFFF)
        self._sequence = secrets.randbits(16)
        self._timestamp = secrets.randbits(32)
        self._marker_next = True

        self._transport: asyncio.DatagramTransport | None = None
        self._bound_port: int = local_port
        self._inbound_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=256)
        self._outbound_buf = bytearray()
        self._partial_wait_ticks = 0

        self._running = False
        self._pacing_task: asyncio.Task[None] | None = None
        self._callback_tasks: set[asyncio.Task[None]] = set()

        self.packets_received = 0
        self.packets_sent = 0
        self.bytes_flushed = 0

    @property
    def bound_port(self) -> int:
        return self._bound_port

    @property
    def outbound_buffered_bytes(self) -> int:
        return len(self._outbound_buf)

    async def start(self) -> None:
        if self._running:
            return
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _RTPDatagramProtocol(self),
            local_addr=(self.local_host, self.local_port),
        )
        self._transport = transport
        sockname = transport.get_extra_info("sockname")
        if sockname:
            self._bound_port = int(sockname[1])
        self._running = True
        self._pacing_task = asyncio.create_task(self._pacing_loop())
        logger.debug(
            "RTP transport bound on udp://%s:%d -> %s:%d",
            self.local_host,
            self._bound_port,
            self.remote_addr[0],
            self.remote_addr[1],
        )

    async def stop(self) -> None:
        self._running = False
        if self._pacing_task is not None:
            self._pacing_task.cancel()
            try:
                await self._pacing_task
            except asyncio.CancelledError:
                pass
            self._pacing_task = None

        for task in list(self._callback_tasks):
            task.cancel()
        if self._callback_tasks:
            await asyncio.gather(*self._callback_tasks, return_exceptions=True)
            self._callback_tasks.clear()

        self._outbound_buf.clear()
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    def send_ulaw(self, ulaw_bytes: bytes) -> None:
        """Queue G.711 mu-law bytes for paced 20 ms RTP transmission."""
        if ulaw_bytes and self._running:
            self._outbound_buf.extend(ulaw_bytes)
            self._partial_wait_ticks = 0

    def send_pcm16(self, pcm16_bytes: bytes, sample_rate: int = PCMU_SAMPLE_RATE) -> None:
        """Resample (if needed), encode to PCMU, and queue for 20 ms RTP pacing."""
        if not pcm16_bytes or not self._running:
            return
        if sample_rate != PCMU_SAMPLE_RATE:
            pcm16_bytes = resample_pcm16(pcm16_bytes, sample_rate, PCMU_SAMPLE_RATE)
        ulaw = pcm16_to_ulaw(pcm16_bytes)
        self.send_ulaw(ulaw)

    def flush_outbound(self) -> int:
        """Immediately drop all queued outbound audio (used on barge-in)."""
        dropped = len(self._outbound_buf)
        if dropped:
            self._outbound_buf.clear()
            self.bytes_flushed += dropped
        self._partial_wait_ticks = 0
        self._marker_next = True
        return dropped

    async def read_pcm16(self, timeout: float | None = None) -> bytes:
        """Read the next decoded 8 kHz PCM16 frame from the inbound queue."""
        if timeout is None:
            return await self._inbound_queue.get()
        return await asyncio.wait_for(self._inbound_queue.get(), timeout=timeout)

    def _on_datagram(self, data: bytes, addr: tuple[str, int]) -> None:
        if not self._running:
            return
        try:
            packet = parse_rtp_packet(data)
        except ValueError as exc:
            logger.debug("Ignoring malformed RTP packet from %s: %s", addr, exc)
            return

        if self.symmetric_rtp and addr != self.remote_addr:
            self.remote_addr = addr

        if packet.payload_type != PT_PCMU or not packet.payload:
            return

        self.packets_received += 1
        pcm16 = ulaw_to_pcm16(packet.payload)

        if self.on_audio is not None:
            result = self.on_audio(pcm16, PCMU_SAMPLE_RATE)
            if asyncio.iscoroutine(result):
                task = asyncio.create_task(result)
                self._callback_tasks.add(task)
                task.add_done_callback(self._callback_tasks.discard)
        else:
            if self._inbound_queue.full():
                try:
                    self._inbound_queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                self._inbound_queue.put_nowait(pcm16)
            except asyncio.QueueFull:
                pass

    async def _pacing_loop(self) -> None:
        """Send 160-byte PCMU frames on a strict 20 ms monotonic schedule."""
        next_tick = time.monotonic()
        while self._running:
            frame: bytes | None = None
            buf_len = len(self._outbound_buf)
            if buf_len >= PCMU_FRAME_BYTES:
                frame = bytes(self._outbound_buf[:PCMU_FRAME_BYTES])
                del self._outbound_buf[:PCMU_FRAME_BYTES]
                self._partial_wait_ticks = 0
            elif buf_len > 0:
                self._partial_wait_ticks += 1
                if self._partial_wait_ticks >= 2:
                    # Flush trailing partial frame padded with mu-law silence
                    pad_len = PCMU_FRAME_BYTES - buf_len
                    frame = bytes(self._outbound_buf) + bytes([ULAW_SILENCE]) * pad_len
                    self._outbound_buf.clear()
                    self._partial_wait_ticks = 0
            else:
                self._marker_next = True

            if frame is not None and self._transport is not None:
                pkt = pack_rtp_packet(
                    payload_type=PT_PCMU,
                    sequence=self._sequence,
                    timestamp=self._timestamp,
                    ssrc=self._ssrc,
                    payload=frame,
                    marker=self._marker_next,
                )
                self._transport.sendto(pkt, self.remote_addr)
                self._marker_next = False
                self._sequence = (self._sequence + 1) & 0xFFFF
                self._timestamp = (self._timestamp + PCMU_FRAME_BYTES) & 0xFFFFFFFF
                self.packets_sent += 1

            next_tick += FRAME_DURATION_S
            now = time.monotonic()
            delay = next_tick - now
            if delay > 0:
                await asyncio.sleep(delay)
            else:
                # If we fell behind by > 100 ms (e.g. event loop pause), resync clock
                if delay < -0.1:
                    next_tick = now
                await asyncio.sleep(0)

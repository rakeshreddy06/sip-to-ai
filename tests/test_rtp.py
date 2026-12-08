"""Unit tests for G.711 mu-law codec, PCM16 resampler, RTP packets, and RTPTransport."""

from __future__ import annotations

import array
import asyncio
import math
import time

import pytest

from sip_to_ai.rtp import (
    PCMU_FRAME_BYTES,
    PT_PCMU,
    RTP_HEADER_SIZE,
    ULAW_SILENCE,
    RTPPacket,
    RTPTransport,
    build_rtp_packet,
    pack_rtp_packet,
    parse_rtp_packet,
    pcm16_to_ulaw,
    resample_pcm16,
    ulaw_to_pcm16,
)


def _sine_pcm16(freq_hz: float, sample_rate: int, num_samples: int, amp: int = 12000) -> bytes:
    samples = array.array(
        "h",
        (
            int(round(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)))
            for i in range(num_samples)
        ),
    )
    return samples.tobytes()


def test_ulaw_silence_and_roundtrip_accuracy():
    # Silence maps cleanly 0 <-> 0xFF
    zeros = bytes(320)
    encoded_silence = pcm16_to_ulaw(zeros)
    assert encoded_silence == bytes([ULAW_SILENCE]) * 160
    assert ulaw_to_pcm16(encoded_silence) == zeros

    # Roundtrip a 440 Hz sine wave within ITU-T G.711 quantization tolerance
    pcm = _sine_pcm16(440.0, 8000, 160, amp=16000)
    ulaw = pcm16_to_ulaw(pcm)
    assert len(ulaw) == 160
    decoded = ulaw_to_pcm16(ulaw)
    assert len(decoded) == 320

    orig_arr = array.array("h")
    orig_arr.frombytes(pcm)
    dec_arr = array.array("h")
    dec_arr.frombytes(decoded)

    max_rel_err = max(
        abs(a - b) / max(abs(a), 256) for a, b in zip(orig_arr, dec_arr, strict=True)
    )
    assert max_rel_err < 0.08


def test_resample_8k_16k_24k():
    # 20 ms at 8 kHz = 160 samples = 320 bytes
    pcm_8k = _sine_pcm16(440.0, 8000, 160)
    pcm_16k = resample_pcm16(pcm_8k, 8000, 16000)
    assert len(pcm_16k) == 640  # 320 samples

    back_8k = resample_pcm16(pcm_16k, 16000, 8000)
    assert len(back_8k) == 320

    # 20 ms at 24 kHz = 480 samples = 960 bytes -> 8 kHz = 160 samples = 320 bytes
    pcm_24k = _sine_pcm16(440.0, 24000, 480)
    down_8k = resample_pcm16(pcm_24k, 24000, 8000)
    assert len(down_8k) == 320

    up_24k = resample_pcm16(pcm_8k, 8000, 24000)
    assert len(up_24k) == 960

    # Identity
    assert resample_pcm16(pcm_8k, 8000, 8000) == pcm_8k


def test_rtp_packet_build_and_parse():
    payload = bytes(range(160))
    raw = pack_rtp_packet(
        payload_type=PT_PCMU,
        sequence=1234,
        timestamp=987654,
        ssrc=0x11223344,
        payload=payload,
        marker=True,
    )
    assert len(raw) == RTP_HEADER_SIZE + 160

    pkt = parse_rtp_packet(raw)
    assert pkt == RTPPacket(
        version=2,
        padding=False,
        extension=False,
        csrc_count=0,
        marker=True,
        payload_type=PT_PCMU,
        sequence=1234,
        timestamp=987654,
        ssrc=0x11223344,
        payload=payload,
    )
    assert build_rtp_packet(pkt) == raw

    with pytest.raises(ValueError):
        parse_rtp_packet(b"\x80\x00\x01")  # too short

    with pytest.raises(ValueError):
        parse_rtp_packet(b"\x00" * 12)  # version 0 != 2


class _RTPPeerProtocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.received: list[tuple[float, bytes]] = []
        self.event = asyncio.Event()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.received.append((time.monotonic(), data))
        self.event.set()


async def test_rtp_transport_duplex_pacing_and_barge_in_flush():
    loop = asyncio.get_running_loop()
    peer_transport, peer = await loop.create_datagram_endpoint(
        _RTPPeerProtocol, local_addr=("127.0.0.1", 0)
    )
    peer_port = peer_transport.get_extra_info("sockname")[1]

    inbound_frames: list[bytes] = []

    def on_audio(pcm16: bytes, rate: int) -> None:
        assert rate == 8000
        inbound_frames.append(pcm16)

    rtp = RTPTransport(
        local_host="127.0.0.1",
        local_port=0,
        remote_addr=("127.0.0.1", peer_port),
        on_audio=on_audio,
    )
    await rtp.start()

    try:
        # 1. Inbound RTP -> decoded PCM16 callback
        in_ulaw = pcm16_to_ulaw(_sine_pcm16(440.0, 8000, 160))
        in_pkt = pack_rtp_packet(PT_PCMU, 1, 160, 0xCAFEBABE, in_ulaw)
        peer_transport.sendto(in_pkt, ("127.0.0.1", rtp.bound_port))
        await asyncio.sleep(0.03)
        assert len(inbound_frames) == 1
        assert len(inbound_frames[0]) == 320

        # 2. Outbound 20 ms pacing (queue 4 frames = 640 bytes mu-law)
        rtp.send_ulaw(bytes([0x55]) * (PCMU_FRAME_BYTES * 4))
        await asyncio.sleep(0.11)
        assert len(peer.received) == 4

        packets = [parse_rtp_packet(raw) for _, raw in peer.received]
        assert all(len(p.payload) == PCMU_FRAME_BYTES for p in packets)
        assert packets[0].marker is True
        assert packets[1].marker is False
        assert packets[1].sequence == (packets[0].sequence + 1) & 0xFFFF
        assert packets[1].timestamp == (packets[0].timestamp + 160) & 0xFFFFFFFF

        # Verify 20 ms spacing (total span across 4 packets ~ 60 ms)
        span = peer.received[3][0] - peer.received[0][0]
        assert 0.045 <= span <= 0.10

        # 3. Barge-in flush_outbound() immediately drops queued frames
        rtp.send_ulaw(bytes([0xAA]) * (PCMU_FRAME_BYTES * 10))
        assert rtp.outbound_buffered_bytes >= PCMU_FRAME_BYTES * 9
        dropped = rtp.flush_outbound()
        assert dropped > 0
        assert rtp.outbound_buffered_bytes == 0
        assert rtp.bytes_flushed == dropped
    finally:
        peer_transport.close()
        await rtp.stop()

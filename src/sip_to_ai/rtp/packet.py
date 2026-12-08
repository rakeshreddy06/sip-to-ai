"""12-byte RTP header parser and builder (RFC 3550)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

RTP_HEADER_SIZE = 12
RTP_VERSION = 2
PT_PCMU = 0

_RTP_HEADER_STRUCT = struct.Struct("!BBHII")


@dataclass(frozen=True, slots=True)
class RTPPacket:
    """Represents a parsed or constructed RTP packet."""

    payload_type: int
    sequence: int
    timestamp: int
    ssrc: int
    payload: bytes
    marker: bool = False
    version: int = RTP_VERSION
    padding: bool = False
    extension: bool = False
    csrc_count: int = 0


def parse_rtp_packet(data: bytes) -> RTPPacket:
    """Parse raw UDP bytes into an RTPPacket."""
    if len(data) < RTP_HEADER_SIZE:
        raise ValueError(f"RTP packet too short: {len(data)} bytes (minimum {RTP_HEADER_SIZE})")

    b0, b1, sequence, timestamp, ssrc = _RTP_HEADER_STRUCT.unpack_from(data, 0)
    version = (b0 >> 6) & 0x03
    if version != RTP_VERSION:
        raise ValueError(f"Unsupported RTP version: {version}")

    padding = bool((b0 >> 5) & 0x01)
    extension = bool((b0 >> 4) & 0x01)
    csrc_count = b0 & 0x0F
    marker = bool((b1 >> 7) & 0x01)
    payload_type = b1 & 0x7F

    offset = RTP_HEADER_SIZE + csrc_count * 4
    if offset > len(data):
        raise ValueError("RTP packet truncated inside CSRC list")

    if extension:
        if offset + 4 > len(data):
            raise ValueError("RTP packet truncated inside extension header")
        _, ext_words = struct.unpack_from("!HH", data, offset)
        offset += 4 + ext_words * 4
        if offset > len(data):
            raise ValueError("RTP packet truncated inside extension payload")

    end = len(data)
    if padding:
        pad_len = data[-1]
        if pad_len == 0 or offset + pad_len > end:
            raise ValueError(f"Invalid RTP padding length: {pad_len}")
        end -= pad_len

    return RTPPacket(
        version=version,
        padding=padding,
        extension=extension,
        csrc_count=csrc_count,
        marker=marker,
        payload_type=payload_type,
        sequence=sequence,
        timestamp=timestamp,
        ssrc=ssrc,
        payload=data[offset:end],
    )


def build_rtp_packet(packet: RTPPacket) -> bytes:
    """Serialize an RTPPacket into wire bytes (12-byte header + payload)."""
    b0 = (
        ((packet.version & 0x03) << 6)
        | ((1 if packet.padding else 0) << 5)
        | ((1 if packet.extension else 0) << 4)
        | (packet.csrc_count & 0x0F)
    )
    b1 = ((1 if packet.marker else 0) << 7) | (packet.payload_type & 0x7F)
    header = _RTP_HEADER_STRUCT.pack(
        b0,
        b1,
        packet.sequence & 0xFFFF,
        packet.timestamp & 0xFFFFFFFF,
        packet.ssrc & 0xFFFFFFFF,
    )
    return header + packet.payload


def pack_rtp_packet(
    payload_type: int,
    sequence: int,
    timestamp: int,
    ssrc: int,
    payload: bytes,
    *,
    marker: bool = False,
) -> bytes:
    """Convenience helper to build a standard 12-byte-header RTP packet."""
    return build_rtp_packet(
        RTPPacket(
            payload_type=payload_type,
            sequence=sequence,
            timestamp=timestamp,
            ssrc=ssrc,
            payload=payload,
            marker=marker,
        )
    )

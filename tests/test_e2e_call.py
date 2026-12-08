"""Automated asyncio SIP UAC + RTP loopback smoke test against extension 2000 (Echo).

Targets SIP_TEST_HOST / SIP_TEST_PORT when set (defaults to 127.0.0.1:5070).
Skips cleanly when no live SIP bridge is reachable so `pytest` stays green offline.
"""

from __future__ import annotations

import asyncio
import os
import random
import re
import socket
import struct
import time
import uuid
from dataclasses import dataclass

import pytest

RTP_HEADER_FMT = "!BBHII"
RTP_HEADER_SIZE = struct.calcsize(RTP_HEADER_FMT)
PCMU_PAYLOAD_TYPE = 0
PCMU_FRAME_SAMPLES = 160  # 20 ms at 8 kHz
PACKET_SPACING_SEC = 0.02
PACKET_COUNT = 10


@dataclass
class SipResponse:
    status_code: int
    reason: str
    headers: dict[str, str]
    body: str


class _UdpQueueProtocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.queue: asyncio.Queue[tuple[bytes, tuple[str, int], float]] = asyncio.Queue()
        self.error: Exception | None = None

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.queue.put_nowait((data, addr, time.perf_counter()))

    def error_received(self, exc: Exception) -> None:
        self.error = exc


def _resolve_local_ip(target_host: str, target_port: int) -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((target_host, target_port))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _parse_sip_response(raw: bytes) -> SipResponse | None:
    text = raw.decode("utf-8", errors="replace")
    if "\r\n\r\n" in text:
        head, body = text.split("\r\n\r\n", 1)
    elif "\n\n" in text:
        head, body = text.split("\n\n", 1)
    else:
        head, body = text, ""

    lines = [line.strip("\r") for line in head.splitlines() if line.strip()]
    if not lines or not lines[0].startswith("SIP/2.0 "):
        return None

    parts = lines[0].split(" ", 2)
    if len(parts) < 2 or not parts[1].isdigit():
        return None

    status_code = int(parts[1])
    reason = parts[2] if len(parts) > 2 else ""
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    return SipResponse(status_code=status_code, reason=reason, headers=headers, body=body)


def _parse_sdp_rtp_target(sdp: str, fallback_host: str) -> tuple[str, int]:
    remote_ip = fallback_host
    remote_port: int | None = None

    for raw_line in sdp.splitlines():
        line = raw_line.strip()
        if line.startswith("c=IN IP4 "):
            candidate = line.split()[2].split("/")[0]
            if candidate and candidate != "0.0.0.0":
                remote_ip = candidate
        elif line.startswith("m=audio "):
            fields = line.split()
            if len(fields) >= 2 and fields[1].isdigit():
                remote_port = int(fields[1])

    if remote_port is None or remote_port <= 0:
        raise AssertionError(f"200 OK SDP did not contain a valid audio port:\n{sdp}")

    return remote_ip, remote_port


def _extract_to_header(resp: SipResponse, default_to: str) -> str:
    return resp.headers.get("to", default_to)


def _build_sip_request(
    method: str,
    target_host: str,
    target_port: int,
    local_ip: str,
    local_sip_port: int,
    call_id: str,
    from_header: str,
    to_header: str,
    cseq: int,
    body: str = "",
    content_type: str | None = None,
) -> bytes:
    branch = f"z9hG4bK-{uuid.uuid4().hex[:12]}"
    request_uri = f"sip:2000@{target_host}:{target_port}"
    body_bytes = body.encode("utf-8")

    lines = [
        f"{method} {request_uri} SIP/2.0",
        f"Via: SIP/2.0/UDP {local_ip}:{local_sip_port};branch={branch};rport",
        "Max-Forwards: 70",
        f"From: {from_header}",
        f"To: {to_header}",
        f"Call-ID: {call_id}",
        f"CSeq: {cseq} {method}",
        f"Contact: <sip:uac@{local_ip}:{local_sip_port}>",
        "User-Agent: sip-to-ai-e2e-pytest",
    ]
    if content_type:
        lines.append(f"Content-Type: {content_type}")
    lines.append(f"Content-Length: {len(body_bytes)}")

    return ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + body_bytes


def _build_sdp(local_ip: str, local_rtp_port: int) -> str:
    lines = [
        "v=0",
        f"o=uac 1000 1000 IN IP4 {local_ip}",
        "s=sip-to-ai-e2e-echo",
        f"c=IN IP4 {local_ip}",
        "t=0 0",
        f"m=audio {local_rtp_port} RTP/AVP 0",
        "a=rtpmap:0 PCMU/8000",
        "a=ptime:20",
        "a=sendrecv",
    ]
    return "\r\n".join(lines) + "\r\n"


def _build_rtp_packet(seq: int, timestamp: int, ssrc: int, payload: bytes) -> bytes:
    # V=2, P=0, X=0, CC=0 -> 0x80; M=0, PT=0 (PCMU) -> 0x00
    header = struct.pack(RTP_HEADER_FMT, 0x80, PCMU_PAYLOAD_TYPE, seq & 0xFFFF, timestamp & 0xFFFFFFFF, ssrc)
    return header + payload


def _parse_rtp_packet(data: bytes) -> tuple[int, int, int, int, bytes] | None:
    if len(data) <= RTP_HEADER_SIZE:
        return None
    b0, b1, seq, timestamp, ssrc = struct.unpack(RTP_HEADER_FMT, data[:RTP_HEADER_SIZE])
    version = (b0 >> 6) & 0x03
    payload_type = b1 & 0x7F
    if version != 2:
        return None
    return payload_type, seq, timestamp, ssrc, data[RTP_HEADER_SIZE:]


async def _wait_for_final_response(
    protocol: _UdpQueueProtocol,
    expected_cseq_method: str,
    timeout: float,
) -> SipResponse:
    deadline = time.perf_counter() + timeout
    while True:
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            raise TimeoutError(f"Timed out waiting for final SIP response to {expected_cseq_method}")
        data, _addr, _ts = await asyncio.wait_for(protocol.queue.get(), timeout=remaining)
        resp = _parse_sip_response(data)
        if resp is None:
            continue
        cseq = resp.headers.get("cseq", "")
        if expected_cseq_method not in cseq:
            continue
        if 100 <= resp.status_code < 200:
            continue
        return resp


async def _run_e2e_echo_smoke(target_host: str, target_port: int) -> tuple[int, float]:
    loop = asyncio.get_running_loop()
    local_ip = _resolve_local_ip(target_host, target_port)

    sip_transport, sip_proto = await loop.create_datagram_endpoint(
        _UdpQueueProtocol,
        local_addr=(local_ip, 0),
    )
    rtp_transport, rtp_proto = await loop.create_datagram_endpoint(
        _UdpQueueProtocol,
        local_addr=(local_ip, 0),
    )

    try:
        local_sip_port = sip_transport.get_extra_info("sockname")[1]
        local_rtp_port = rtp_transport.get_extra_info("sockname")[1]

        call_id = f"{uuid.uuid4().hex}@{local_ip}"
        from_tag = uuid.uuid4().hex[:10]
        from_header = f"<sip:uac@{local_ip}>;tag={from_tag}"
        to_header = f"<sip:2000@{target_host}:{target_port}>"

        # 1. Send INVITE to ext 2000 (Echo)
        sdp_offer = _build_sdp(local_ip, local_rtp_port)
        invite_pkt = _build_sip_request(
            method="INVITE",
            target_host=target_host,
            target_port=target_port,
            local_ip=local_ip,
            local_sip_port=local_sip_port,
            call_id=call_id,
            from_header=from_header,
            to_header=to_header,
            cseq=1,
            body=sdp_offer,
            content_type="application/sdp",
        )
        sip_transport.sendto(invite_pkt, (target_host, target_port))

        try:
            invite_resp = await _wait_for_final_response(sip_proto, "INVITE", timeout=2.0)
        except (TimeoutError, ConnectionRefusedError, OSError) as exc:
            pytest.skip(
                f"No live SIP bridge reachable at {target_host}:{target_port} "
                f"({exc}). Start the stack with `docker compose up` or set SIP_TEST_HOST/SIP_TEST_PORT."
            )

        assert invite_resp.status_code == 200, (
            f"Expected 200 OK for INVITE to ext 2000, got {invite_resp.status_code} {invite_resp.reason}"
        )

        dialog_to = _extract_to_header(invite_resp, to_header)
        remote_rtp_ip, remote_rtp_port = _parse_sdp_rtp_target(invite_resp.body, target_host)

        # 2. Send ACK
        ack_pkt = _build_sip_request(
            method="ACK",
            target_host=target_host,
            target_port=target_port,
            local_ip=local_ip,
            local_sip_port=local_sip_port,
            call_id=call_id,
            from_header=from_header,
            to_header=dialog_to,
            cseq=1,
        )
        sip_transport.sendto(ack_pkt, (target_host, target_port))

        # 3. Stream 10 PCMU RTP packets at 20 ms spacing and collect echoed packets
        ssrc = random.randint(1, 0x7FFFFFFF)
        base_seq = random.randint(1000, 30000)
        send_times: list[float] = []
        echoed_packets: list[tuple[float, int, bytes]] = []

        async def _recv_rtp() -> None:
            while True:
                data, _addr, recv_ts = await rtp_proto.queue.get()
                parsed = _parse_rtp_packet(data)
                if parsed is None:
                    continue
                payload_type, seq, _ts, _pkt_ssrc, payload = parsed
                if payload_type == PCMU_PAYLOAD_TYPE and len(payload) > 0:
                    echoed_packets.append((recv_ts, seq, payload))

        recv_task = asyncio.create_task(_recv_rtp())
        try:
            # Non-silent PCMU test tone pattern (160 bytes = 20 ms)
            pcmu_payload = bytes([0x55 if i % 2 == 0 else 0xD5 for i in range(PCMU_FRAME_SAMPLES)])
            for i in range(PACKET_COUNT):
                rtp_pkt = _build_rtp_packet(
                    seq=base_seq + i,
                    timestamp=i * PCMU_FRAME_SAMPLES,
                    ssrc=ssrc,
                    payload=pcmu_payload,
                )
                send_times.append(time.perf_counter())
                rtp_transport.sendto(rtp_pkt, (remote_rtp_ip, remote_rtp_port))
                if i < PACKET_COUNT - 1:
                    await asyncio.sleep(PACKET_SPACING_SEC)

            # Wait up to 1.5s for echoed RTP packets to arrive
            wait_deadline = time.perf_counter() + 1.5
            while len(echoed_packets) < PACKET_COUNT and time.perf_counter() < wait_deadline:
                await asyncio.sleep(0.02)
        finally:
            recv_task.cancel()
            try:
                await recv_task
            except asyncio.CancelledError:
                pass

        assert len(echoed_packets) > 0, (
            f"Sent {PACKET_COUNT} PCMU RTP packets to {remote_rtp_ip}:{remote_rtp_port}, "
            "but received 0 echoed RTP packets."
        )

        # Measure round-trip latency from first packet sent to first echoed packet received
        rtt_ms = (echoed_packets[0][0] - send_times[0]) * 1000.0
        assert 0.0 <= rtt_ms < 2000.0, f"Unexpected RTP round-trip latency: {rtt_ms:.2f} ms"

        # 4. Send BYE and expect 200 OK
        bye_pkt = _build_sip_request(
            method="BYE",
            target_host=target_host,
            target_port=target_port,
            local_ip=local_ip,
            local_sip_port=local_sip_port,
            call_id=call_id,
            from_header=from_header,
            to_header=dialog_to,
            cseq=2,
        )
        sip_transport.sendto(bye_pkt, (target_host, target_port))
        bye_resp = await _wait_for_final_response(sip_proto, "BYE", timeout=3.0)
        assert bye_resp.status_code == 200, (
            f"Expected 200 OK for BYE, got {bye_resp.status_code} {bye_resp.reason}"
        )

        return len(echoed_packets), rtt_ms
    finally:
        sip_transport.close()
        rtp_transport.close()


def test_e2e_echo_call() -> None:
    """INVITE ext 2000 -> 200 OK -> ACK -> 10 PCMU RTP packets -> verify echo & RTT -> BYE -> 200 OK."""
    target_host = os.environ.get("SIP_TEST_HOST", "127.0.0.1").strip() or "127.0.0.1"
    target_port_raw = os.environ.get("SIP_TEST_PORT", "5070").strip() or "5070"
    if not re.fullmatch(r"\d+", target_port_raw):
        pytest.fail(f"Invalid SIP_TEST_PORT value: {target_port_raw!r}")
    target_port = int(target_port_raw)

    echoed_count, rtt_ms = asyncio.run(_run_e2e_echo_smoke(target_host, target_port))
    print(f"E2E Echo call passed: received {echoed_count}/{PACKET_COUNT} RTP packets, first-packet RTT={rtt_ms:.2f} ms")

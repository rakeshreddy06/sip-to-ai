"""Unit tests for pure-Python SIP parser/serializer, SDP negotiation, and SIPServer."""

from __future__ import annotations

import asyncio

import pytest

from sip_to_ai.sip import (
    PortPool,
    SIPDialog,
    SIPServer,
    build_response,
    build_sdp_answer,
    parse_sdp,
    parse_sip_message,
    serialize_sip_message,
)

SAMPLE_SDP_OFFER = (
    b"v=0\r\n"
    b"o=asterisk 12345 12345 IN IP4 127.0.0.1\r\n"
    b"s=Asterisk\r\n"
    b"c=IN IP4 127.0.0.1\r\n"
    b"t=0 0\r\n"
    b"m=audio 10204 RTP/AVP 0 101\r\n"
    b"a=rtpmap:0 PCMU/8000\r\n"
    b"a=rtpmap:101 telephone-event/8000\r\n"
    b"a=ptime:20\r\n"
    b"a=sendrecv\r\n"
)


def _make_invite(call_id: str = "call-1@test", ext: str = "2001", body: bytes = SAMPLE_SDP_OFFER) -> bytes:
    return (
        f"INVITE sip:{ext}@127.0.0.1:5070 SIP/2.0\r\n"
        f"Via: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bK-{call_id}\r\n"
        f"From: <sip:1001@127.0.0.1>;tag=from-tag-1\r\n"
        f"To: <sip:{ext}@127.0.0.1>\r\n"
        f"Call-ID: {call_id}\r\n"
        f"CSeq: 1 INVITE\r\n"
        f"Contact: <sip:1001@127.0.0.1:5060>\r\n"
        f"Content-Type: application/sdp\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"\r\n"
    ).encode() + body


def test_sip_parse_serialize_roundtrip_and_extension():
    raw = _make_invite(call_id="abc-123", ext="2001")
    msg = parse_sip_message(raw)
    assert msg.is_request is True
    assert msg.method == "INVITE"
    assert msg.call_id == "abc-123"
    assert msg.cseq_parts == (1, "INVITE")
    assert msg.extract_extension() == "2001"
    assert msg.body == SAMPLE_SDP_OFFER

    reparsed = parse_sip_message(serialize_sip_message(msg))
    assert reparsed.method == "INVITE"
    assert reparsed.call_id == "abc-123"
    assert reparsed.body == SAMPLE_SDP_OFFER

    resp = build_response(msg, 200, "OK", to_tag="tag-xyz")
    assert resp.is_request is False
    assert resp.status_code == 200
    assert ";tag=tag-xyz" in resp.to_header


def test_sip_compact_headers():
    raw = (
        b"OPTIONS sip:2000@127.0.0.1 SIP/2.0\r\n"
        b"v: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bK1\r\n"
        b"f: <sip:1001@127.0.0.1>;tag=1\r\n"
        b"t: <sip:2000@127.0.0.1>\r\n"
        b"i: compact-call-id\r\n"
        b"CSeq: 42 OPTIONS\r\n"
        b"l: 0\r\n\r\n"
    )
    msg = parse_sip_message(raw)
    assert msg.call_id == "compact-call-id"
    assert msg.extract_extension() == "2000"
    assert len(msg.via_headers) == 1


def test_sdp_parse_and_answer():
    offer = parse_sdp(SAMPLE_SDP_OFFER)
    assert offer.remote_ip == "127.0.0.1"
    assert offer.remote_port == 10204
    assert offer.has_pcmu is True
    assert offer.ptime == 20
    assert offer.telephone_event_pt == 101

    answer = build_sdp_answer("10.0.0.5", 10002, session_id=999, telephone_event_pt=101)
    parsed_ans = parse_sdp(answer)
    assert parsed_ans.remote_ip == "10.0.0.5"
    assert parsed_ans.remote_port == 10002
    assert parsed_ans.has_pcmu is True
    assert parsed_ans.ptime == 20
    assert parsed_ans.telephone_event_pt == 101


def test_port_pool_allocation_release_and_exhaustion():
    pool = PortPool(10000, 10001)
    p1 = pool.allocate()
    p2 = pool.allocate()
    assert {p1, p2} == {10000, 10001}
    assert pool.available_count == 0
    with pytest.raises(RuntimeError):
        pool.allocate()

    pool.release(p1)
    pool.release(p1)  # idempotent
    assert pool.available_count == 1
    assert pool.allocate() == p1


class _UDPTestClient(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.queue.put_nowait(data)


async def _recv_sip(client: _UDPTestClient, timeout: float = 1.0):
    data = await asyncio.wait_for(client.queue.get(), timeout=timeout)
    return parse_sip_message(data)


async def test_sip_server_options_invite_ack_bye_releases_port():
    started: list[SIPDialog] = []
    ended: list[tuple[str, str]] = []

    async def on_start(dialog: SIPDialog) -> None:
        started.append(dialog)

    async def on_end(dialog: SIPDialog, reason: str) -> None:
        ended.append((dialog.call_id, reason))

    server = SIPServer(
        listen_host="127.0.0.1",
        listen_port=0,
        advertise_ip="127.0.0.1",
        rtp_port_min=10000,
        rtp_port_max=10005,
        on_call_started=on_start,
        on_call_ended=on_end,
    )
    await server.start()

    loop = asyncio.get_running_loop()
    transport, client = await loop.create_datagram_endpoint(
        _UDPTestClient, local_addr=("127.0.0.1", 0)
    )
    server_addr = ("127.0.0.1", server.bound_port)

    try:
        # 1. OPTIONS
        options_req = (
            b"OPTIONS sip:sip-to-ai@127.0.0.1 SIP/2.0\r\n"
            b"Via: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bKopt\r\n"
            b"From: <sip:1001@127.0.0.1>;tag=opt1\r\n"
            b"To: <sip:sip-to-ai@127.0.0.1>\r\n"
            b"Call-ID: opt-1\r\n"
            b"CSeq: 1 OPTIONS\r\n"
            b"Content-Length: 0\r\n\r\n"
        )
        transport.sendto(options_req, server_addr)
        opt_resp = await _recv_sip(client)
        assert opt_resp.status_code == 200
        assert "INVITE" in (opt_resp.get_header("Allow") or "")

        # 2. INVITE -> 100, 180, 200 OK
        transport.sendto(_make_invite(call_id="c-100", ext="2001"), server_addr)
        r1 = await _recv_sip(client)
        r2 = await _recv_sip(client)
        r3 = await _recv_sip(client)
        assert [r1.status_code, r2.status_code, r3.status_code] == [100, 180, 200]
        assert len(started) == 1
        assert started[0].extension == "2001"
        allocated_port = started[0].local_rtp_port
        assert allocated_port in server.port_pool.in_use

        ans_sdp = parse_sdp(r3.body)
        assert ans_sdp.remote_port == allocated_port
        assert ans_sdp.has_pcmu is True

        # 3. ACK
        ack = (
            f"ACK sip:2001@127.0.0.1:{server.bound_port} SIP/2.0\r\n"
            f"Via: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bKack1\r\n"
            f"From: <sip:1001@127.0.0.1>;tag=from-tag-1\r\n"
            f"To: {r3.to_header}\r\n"
            f"Call-ID: c-100\r\n"
            f"CSeq: 1 ACK\r\n"
            f"Content-Length: 0\r\n\r\n"
        ).encode()
        transport.sendto(ack, server_addr)
        await asyncio.sleep(0.02)
        assert server.active_dialogs["c-100"].state == "confirmed"

        # 4. BYE -> 200 OK and port released
        bye = (
            f"BYE sip:2001@127.0.0.1:{server.bound_port} SIP/2.0\r\n"
            f"Via: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bKbye1\r\n"
            f"From: <sip:1001@127.0.0.1>;tag=from-tag-1\r\n"
            f"To: {r3.to_header}\r\n"
            f"Call-ID: c-100\r\n"
            f"CSeq: 2 BYE\r\n"
            f"Content-Length: 0\r\n\r\n"
        ).encode()
        transport.sendto(bye, server_addr)
        bye_resp = await _recv_sip(client)
        assert bye_resp.status_code == 200
        assert allocated_port not in server.port_pool.in_use
        assert ended == [("c-100", "bye")]
    finally:
        transport.close()
        await server.stop()


async def test_sip_server_cancel_and_error_release_ports():
    async def failing_start(dialog: SIPDialog) -> None:
        if dialog.extension == "2999":
            raise RuntimeError("boom")

    server = SIPServer(
        listen_host="127.0.0.1",
        listen_port=0,
        advertise_ip="127.0.0.1",
        rtp_port_min=10010,
        rtp_port_max=10012,
        on_call_started=failing_start,
    )
    await server.start()

    loop = asyncio.get_running_loop()
    transport, client = await loop.create_datagram_endpoint(
        _UDPTestClient, local_addr=("127.0.0.1", 0)
    )
    server_addr = ("127.0.0.1", server.bound_port)

    try:
        # Failure in on_call_started -> 500 + port released
        transport.sendto(_make_invite(call_id="c-err", ext="2999"), server_addr)
        statuses = [(await _recv_sip(client)).status_code for _ in range(3)]
        assert statuses == [100, 180, 500]
        assert len(server.port_pool.in_use) == 0

        # Non-PCMU SDP -> 488 + no port allocated
        bad_sdp = (
            b"v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nc=IN IP4 127.0.0.1\r\n"
            b"t=0 0\r\nm=audio 10204 RTP/AVP 8\r\na=rtpmap:8 PCMA/8000\r\n"
        )
        transport.sendto(_make_invite(call_id="c-pcma", ext="2000", body=bad_sdp), server_addr)
        resp_488 = await _recv_sip(client)
        assert resp_488.status_code == 488
        assert len(server.port_pool.in_use) == 0

        # INVITE then CANCEL -> 200 OK + 487 + port released
        transport.sendto(_make_invite(call_id="c-cancel", ext="2000"), server_addr)
        _ = [await _recv_sip(client) for _ in range(3)]
        cancel = (
            f"CANCEL sip:2000@127.0.0.1:{server.bound_port} SIP/2.0\r\n"
            f"Via: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bK-c-cancel\r\n"
            f"From: <sip:1001@127.0.0.1>;tag=from-tag-1\r\n"
            f"To: <sip:2000@127.0.0.1>\r\n"
            f"Call-ID: c-cancel\r\n"
            f"CSeq: 1 CANCEL\r\n"
            f"Content-Length: 0\r\n\r\n"
        ).encode()
        transport.sendto(cancel, server_addr)
        c1 = await _recv_sip(client)
        c2 = await _recv_sip(client)
        assert {c1.status_code, c2.status_code} == {200, 487}
        assert len(server.port_pool.in_use) == 0
    finally:
        transport.close()
        await server.stop()

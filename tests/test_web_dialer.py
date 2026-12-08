"""Unit and integration tests for the single-port Web QR Dialer server."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import pytest
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed

from sip_to_ai.ai import AudioChunk, SessionConfig, Transcript
from sip_to_ai.config import Config
from sip_to_ai.web import WS_CLOSE_TOO_MANY_CALLS, WS_CLOSE_UNAUTHORIZED, WebDialerServer


async def _http_get(
    port: int, path: str, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, str], bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        req_headers = {"Host": f"127.0.0.1:{port}", "Connection": "close"}
        if headers:
            req_headers.update(headers)
        lines = [f"GET {path} HTTP/1.1"]
        for k, v in req_headers.items():
            lines.append(f"{k}: {v}")
        raw_req = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")
        writer.write(raw_req)
        await writer.drain()
        raw_resp = await reader.read()
    finally:
        writer.close()
        await writer.wait_closed()

    head, _, body = raw_resp.partition(b"\r\n\r\n")
    head_lines = head.decode("utf-8", errors="replace").splitlines()
    status_code = int(head_lines[0].split(" ", 2)[1])
    resp_headers: dict[str, str] = {}
    for line in head_lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            resp_headers[k.strip().lower()] = v.strip()
    return status_code, resp_headers, body


async def test_web_dialer_http_endpoints_show_only_three_personas_and_hide_transcript():
    cfg = Config.from_env(
        {
            "WEB_HOST": "127.0.0.1",
            "WEB_PORT": "0",
            "WEB_PUBLIC_URL": "https://demo.trycloudflare.com",
            "WEB_ACCESS_TOKEN": "magic-token",
            "WEB_MAX_CONCURRENT_CALLS": "2",
        }
    )
    server = WebDialerServer(cfg)
    await server.start()

    try:
        # 1. GET / — 3 personas only, inline QR code + Add Friends invite card, no transcript UI
        status, headers, body = await _http_get(server.bound_port, "/")
        html_text = body.decode("utf-8")
        assert status == 200
        assert "text/html" in headers["content-type"]
        assert "Trivia" in html_text
        assert "Brutally Roast You" in html_text
        assert "Lover" in html_text
        assert "Echo Test" not in html_text
        assert "Noir Detective" not in html_text
        assert "transcriptFeed" not in html_text
        assert "<svg" in html_text
        assert 'viewBox="0 0 ' in html_text
        assert "Add Friends to Join This Call" in html_text
        assert "https://demo.trycloudflare.com/?token=magic-token" in html_text
        assert "/qr" in html_text
        assert "canvas" in html_text
        assert "https://cdn" not in html_text
        assert "unpkg.com" not in html_text

        # 2. GET /qr — scalable inline SVG (with viewBox) + Add Friends heading + only 3 personas
        status, headers, body = await _http_get(server.bound_port, "/qr")
        qr_html = body.decode("utf-8")
        assert status == 200
        assert "<svg" in qr_html
        assert 'viewBox="0 0 ' in qr_html
        assert "Add Friends to Join This Call" in qr_html
        assert "https://demo.trycloudflare.com/?token=magic-token" in qr_html
        assert "Trivia" in qr_html
        assert "Brutally Roast You" in qr_html
        assert "Lover" in qr_html
        assert "Echo Test" not in qr_html
        assert "Pitch" not in qr_html

        # 3. GET /api/hotlines — returns ONLY the 3 public personas
        status, headers, body = await _http_get(server.bound_port, "/api/hotlines")
        assert status == 200
        assert "application/json" in headers["content-type"]
        hotlines = json.loads(body.decode("utf-8"))
        assert [h["extension"] for h in hotlines] == ["2001", "2002", "2003"]
        assert [h["name"] for h in hotlines] == ["Trivia", "Brutally Roast You", "Lover"]

        # 4. GET /health
        status, _, body = await _http_get(server.bound_port, "/health")
        assert status == 200
        health = json.loads(body.decode("utf-8"))
        assert health == {"status": "ok", "active_web_calls": 0, "max_web_calls": 2}

        # 5. Unknown path -> 404
        status, _, _ = await _http_get(server.bound_port, "/does-not-exist")
        assert status == 404
    finally:
        await server.stop()


async def test_qr_uses_forwarded_headers_when_public_url_empty():
    cfg = Config.from_env({"WEB_HOST": "127.0.0.1", "WEB_PORT": "0"})
    server = WebDialerServer(cfg)
    await server.start()
    try:
        status, _, body = await _http_get(
            server.bound_port,
            "/qr",
            headers={"X-Forwarded-Proto": "https", "Host": "hotline.example.org"},
        )
        assert status == 200
        assert "https://hotline.example.org/" in body.decode("utf-8")
    finally:
        await server.stop()


async def test_ws_token_rejection_4401():
    cfg = Config.from_env(
        {
            "WEB_HOST": "127.0.0.1",
            "WEB_PORT": "0",
            "WEB_ACCESS_TOKEN": "topsecret",
        }
    )
    server = WebDialerServer(cfg)
    await server.start()
    try:
        url = f"ws://127.0.0.1:{server.bound_port}/ws/call?ext=2000&token=wrong"
        async with ws_connect(url, proxy=None) as ws:
            msg = json.loads(await ws.recv())
            assert msg["type"] == "error"
            with pytest.raises(ConnectionClosed) as exc_info:
                await ws.recv()
            assert exc_info.value.rcvd is not None
            assert exc_info.value.rcvd.code == WS_CLOSE_UNAUTHORIZED
    finally:
        await server.stop()


async def test_ws_concurrent_limit_4429_and_echo_roundtrip():
    cfg = Config.from_env(
        {
            "WEB_HOST": "127.0.0.1",
            "WEB_PORT": "0",
            "WEB_ACCESS_TOKEN": "ok-token",
            "WEB_MAX_CONCURRENT_CALLS": "1",
        }
    )
    server = WebDialerServer(cfg)
    await server.start()
    try:
        url = f"ws://127.0.0.1:{server.bound_port}/ws/call?ext=2000&token=ok-token"
        async with ws_connect(url, proxy=None) as ws1:
            connected_msg = json.loads(await ws1.recv())
            assert connected_msg["type"] == "status"
            assert connected_msg["state"] == "connected"
            assert connected_msg["extension"] == "2000"

            fmt_msg = json.loads(await ws1.recv())
            assert fmt_msg == {"type": "audio_format", "sampleRate": 16000}

            # Health reflects active call
            _, _, body = await _http_get(server.bound_port, "/health")
            assert json.loads(body.decode("utf-8"))["active_web_calls"] == 1

            # Second caller hits concurrent limit -> 4429
            async with ws_connect(url, proxy=None) as ws2:
                err_msg = json.loads(await ws2.recv())
                assert err_msg["type"] == "error"
                with pytest.raises(ConnectionClosed) as exc_info:
                    await ws2.recv()
                assert exc_info.value.rcvd is not None
                assert exc_info.value.rcvd.code == WS_CLOSE_TOO_MANY_CALLS

            # Live binary PCM16 echo roundtrip
            pcm_frame = b"\x01\x02\x03\x04" * 160
            await ws1.send(pcm_frame)
            echoed = await asyncio.wait_for(ws1.recv(), timeout=1.0)
            assert echoed == pcm_frame

            # DTMF event handling
            await ws1.send(json.dumps({"type": "dtmf", "digit": "7"}))
            dtmf_resp = json.loads(await asyncio.wait_for(ws1.recv(), timeout=1.0))
            assert dtmf_resp["type"] == "status"
            assert dtmf_resp["state"] == "dtmf"
            assert dtmf_resp["digit"] == "7"

            # Graceful hangup returns metadata-only recap summary (no AI text)
            await ws1.send(json.dumps({"type": "hangup"}))
            summary = json.loads(await asyncio.wait_for(ws1.recv(), timeout=1.0))
            assert summary["type"] == "summary"
            assert summary["extension"] == "2000"
            assert summary["dtmfDigits"] == "7"
            assert "transcripts" not in summary
            assert "transcriptCount" not in summary

        await asyncio.sleep(0.05)
        assert server.active_call_count == 0
    finally:
        await server.stop()


async def test_ws_keeps_ai_transcript_strictly_in_background(caplog: pytest.LogCaptureFixture):
    """Transcript events are logged on the server and never sent to the browser."""

    class _TranscriptMockProvider:
        async def connect(self, session_config: SessionConfig) -> None:
            pass

        async def send_audio(self, pcm16_bytes: bytes, sample_rate: int) -> None:
            pass

        async def receive_events(self):
            yield Transcript(role="assistant", text="Hidden AI roast line")
            yield AudioChunk(pcm16=b"\x10\x20" * 80, sample_rate=24000)

        async def close(self) -> None:
            pass

    cfg = Config.from_env({"WEB_HOST": "127.0.0.1", "WEB_PORT": "0"})
    server = WebDialerServer(cfg, provider_factory=lambda ext, c: _TranscriptMockProvider())
    await server.start()

    try:
        url = f"ws://127.0.0.1:{server.bound_port}/ws/call?ext=2002"
        with caplog.at_level(logging.INFO, logger="sip_to_ai.web.server"):
            async with ws_connect(url, proxy=None) as ws:
                received_json: list[dict[str, Any]] = []
                received_binary: list[bytes] = []
                async for msg in ws:
                    if isinstance(msg, (bytes, bytearray)):
                        received_binary.append(bytes(msg))
                    else:
                        received_json.append(json.loads(msg))

        # Audio arrived cleanly, but zero transcript frames or AI text were sent to client
        assert received_binary == [b"\x10\x20" * 80]
        assert all(m.get("type") != "transcript" for m in received_json)
        assert "Hidden AI roast line" not in json.dumps(received_json)

        summaries = [m for m in received_json if m.get("type") == "summary"]
        assert len(summaries) == 1
        assert summaries[0]["hotlineName"] == "Brutally Roast You"
        assert "transcripts" not in summaries[0]

        # Logged in server background
        assert any("Hidden AI roast line" in rec.message for rec in caplog.records)
    finally:
        await server.stop()


async def test_live_group_call_room_qr_and_mix_minus():
    """Host creates a live call room with QR code; a friend joins the same call and hears audio."""
    cfg = Config.from_env(
        {
            "WEB_HOST": "127.0.0.1",
            "WEB_PORT": "0",
            "WEB_PUBLIC_URL": "https://demo.sslip.io",
            "WEB_ACCESS_TOKEN": "room-secret",
            "WEB_MAX_CONCURRENT_CALLS": "1",
        }
    )
    server = WebDialerServer(cfg)
    await server.start()

    try:
        # Direct laptop page embeds the default token so clicking Call works directly on /
        status, _, body = await _http_get(server.bound_port, "/")
        assert status == 200
        assert 'DEFAULT_TOKEN = "room-secret"' in body.decode("utf-8")

        base_ws = f"ws://127.0.0.1:{server.bound_port}/ws/call"
        async with ws_connect(f"{base_ws}?ext=2000&token=room-secret", proxy=None) as host_ws:
            host_connected = json.loads(await host_ws.recv())
            assert host_connected["state"] == "connected"
            room_id = host_connected["roomId"]
            assert room_id
            assert host_connected["participants"] == 1
            assert f"room={room_id}" in host_connected["inviteUrl"]
            assert 'viewBox="0 0 ' in host_connected["qrSvg"]
            _ = json.loads(await host_ws.recv())  # audio_format

            # Room QR page renders that exact room link
            status, _, qr_body = await _http_get(
                server.bound_port, f"/qr?room={room_id}&ext=2000"
            )
            assert status == 200
            qr_html = qr_body.decode("utf-8")
            assert f"room={room_id}" in qr_html
            assert 'viewBox="0 0 ' in qr_html

            # Friend joins the same room even when WEB_MAX_CONCURRENT_CALLS=1
            async with ws_connect(
                f"{base_ws}?ext=2000&room={room_id}&token=room-secret", proxy=None
            ) as friend_ws:
                friend_connected = json.loads(await friend_ws.recv())
                assert friend_connected["state"] == "connected"
                assert friend_connected["roomId"] == room_id
                assert friend_connected["participants"] == 2
                _ = json.loads(await friend_ws.recv())  # audio_format

                # Host receives live room participant update (2 in call)
                room_update = json.loads(await asyncio.wait_for(host_ws.recv(), timeout=1.0))
                assert room_update["type"] == "room"
                assert room_update["participants"] == 2

                # Host sends 20ms PCM16 frame; friend receives mixed audio
                host_pcm = (b"\x10\x01" * 320)  # 640 bytes @ 16kHz
                await host_ws.send(host_pcm)

                received_audio = False
                for _ in range(5):
                    msg = await asyncio.wait_for(friend_ws.recv(), timeout=1.0)
                    if isinstance(msg, (bytes, bytearray)) and len(msg) > 0:
                        received_audio = True
                        break
                assert received_audio

                # Friend hangs up cleanly while host remains in call
                await friend_ws.send(json.dumps({"type": "hangup"}))
                while True:
                    msg = await asyncio.wait_for(friend_ws.recv(), timeout=1.0)
                    if isinstance(msg, str) and json.loads(msg).get("type") == "summary":
                        break

            # Host gets updated room count back to 1
            while True:
                msg = await asyncio.wait_for(host_ws.recv(), timeout=1.0)
                if isinstance(msg, str):
                    parsed = json.loads(msg)
                    if parsed.get("type") == "room":
                        assert parsed["participants"] == 1
                        break

            await host_ws.send(json.dumps({"type": "hangup"}))

        await asyncio.sleep(0.05)
        assert server.active_call_count == 0
    finally:
        await server.stop()

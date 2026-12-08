"""Single-port HTTP + WebSocket Web QR Dialer server with live multi-person call rooms."""

from __future__ import annotations

import array
import asyncio
import json
import logging
import secrets
import sys
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from sip_to_ai.ai import AudioChunk, Interrupt, SessionConfig, ToolCall, Transcript
from sip_to_ai.ai.base import VoiceProvider
from sip_to_ai.config import Config
from sip_to_ai.features.hotlines import list_hotlines
from sip_to_ai.rtp.codec import resample_pcm16
from sip_to_ai.session import (
    ProviderFactory,
    create_provider_for_extension,
    resolve_extension_persona,
)

from .ui import generate_qr_svg, render_dialer_html, render_qr_html

logger = logging.getLogger(__name__)

WS_CLOSE_UNAUTHORIZED = 4401
WS_CLOSE_TOO_MANY_CALLS = 4429
WEB_INPUT_SAMPLE_RATE = 16000
ROOM_FRAME_SAMPLES = 320  # 20ms @ 16kHz
ROOM_FRAME_BYTES = ROOM_FRAME_SAMPLES * 2  # 640 bytes PCM16
MAX_PARTICIPANTS_PER_ROOM = 6
MAX_AI_BUFFER_BYTES = WEB_INPUT_SAMPLE_RATE * 2 * 2  # 2 seconds cap
_NEED_BYTESWAP = sys.byteorder != "little"


def _mix_pcm16_frames(frames: list[bytes]) -> bytes:
    """Sum one or more equal-length 16-bit signed little-endian PCM frames with clipping."""
    if len(frames) == 1:
        return frames[0]

    acc: list[int] | None = None
    for raw in frames:
        arr = array.array("h")
        arr.frombytes(raw[: len(raw) - (len(raw) % 2)])
        if _NEED_BYTESWAP:
            arr.byteswap()
        if acc is None:
            acc = list(arr)
        else:
            for i in range(min(len(acc), len(arr))):
                acc[i] += arr[i]

    if acc is None:
        return b""

    out = array.array(
        "h",
        (32767 if v > 32767 else -32768 if v < -32768 else v for v in acc),
    )
    if _NEED_BYTESWAP:
        out.byteswap()
    return out.tobytes()


@dataclass(slots=True)
class _Participant:
    participant_id: str
    ws: ServerConnection
    joined_at: float = field(default_factory=time.monotonic)
    announced_rate: int = 16000
    dtmf_digits: list[str] = field(default_factory=list)
    rx_buf: bytearray = field(default_factory=bytearray)
    leave_event: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(slots=True)
class _CallRoom:
    room_id: str
    extension: str
    hotline_name: str
    hotline_dict: dict[str, Any]
    provider: VoiceProvider
    initial_out_rate: int
    max_seconds: int
    invite_url: str
    qr_svg: str
    started_at: float = field(default_factory=time.monotonic)
    participants: dict[str, _Participant] = field(default_factory=dict)
    ai_out_buf: bytearray = field(default_factory=bytearray)
    transcripts: list[dict[str, str]] = field(default_factory=list)
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    tx_task: asyncio.Task[None] | None = None
    mixer_task: asyncio.Task[None] | None = None
    wd_task: asyncio.Task[None] | None = None
    closed: bool = False


def _http_response(status: HTTPStatus, content_type: str, body: bytes) -> Response:
    headers = Headers(
        [
            ("Content-Type", content_type),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
        ]
    )
    return Response(int(status), status.phrase, headers, body)


class WebDialerServer:
    """Hosts /, /qr, /api/hotlines, /health, and WS /ws/call (with live group rooms)."""

    def __init__(
        self,
        config: Config,
        *,
        provider_factory: ProviderFactory = create_provider_for_extension,
    ) -> None:
        self.config = config
        self._provider_factory = provider_factory
        self._server: Server | None = None
        self._bound_port: int = config.web_port
        self._rooms: dict[str, _CallRoom] = {}

    @property
    def bound_port(self) -> int:
        return self._bound_port

    @property
    def active_call_count(self) -> int:
        return len(self._rooms)

    async def start(self) -> None:
        if self._server is not None:
            return
        self._server = await serve(
            self._ws_handler,
            self.config.web_host,
            self.config.web_port,
            process_request=self._process_request,
            max_size=None,
        )
        if self._server.sockets:
            self._bound_port = int(self._server.sockets[0].getsockname()[1])
        logger.info(
            "Web QR Dialer listening on http://%s:%d (max_calls=%d, max_seconds=%d)",
            self.config.web_host,
            self._bound_port,
            self.config.web_max_concurrent_calls,
            self.config.web_max_call_seconds,
        )

    async def stop(self) -> None:
        for room in list(self._rooms.values()):
            await self._close_room(room)
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        logger.info("Web QR Dialer stopped")

    def _base_url_from_headers(self, headers: Headers | None) -> str:
        if self.config.web_public_url:
            return self.config.web_public_url.rstrip("/")
        hdrs = headers or Headers()
        proto = (hdrs.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
        host = (
            hdrs.get("X-Forwarded-Host")
            or hdrs.get("Host")
            or f"{self.config.resolved_advertise_ip()}:{self._bound_port}"
        )
        host = host.split(",")[0].strip()
        return f"{proto}://{host}"

    def _build_share_url(
        self,
        headers: Headers | None,
        *,
        room_id: str | None = None,
        ext: str | None = None,
    ) -> str:
        base = self._base_url_from_headers(headers)
        params: dict[str, str] = {}
        if room_id:
            params["room"] = room_id
        if ext:
            params["ext"] = ext
        if self.config.web_access_token:
            params["token"] = self.config.web_access_token
        if params:
            return f"{base}/?{urlencode(params)}"
        return f"{base}/"

    def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        parsed = urlsplit(request.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        # Let /ws/call upgrade to WebSocket
        if path == "/ws/call":
            return None

        if path == "/":
            room_id = (query.get("room", [""])[0] or "").strip() or None
            ext = (query.get("ext", [""])[0] or "").strip() or None
            share_url = self._build_share_url(request.headers, room_id=room_id, ext=ext)
            page = render_dialer_html(
                list_hotlines(),
                share_url=share_url,
                default_token=self.config.web_access_token,
                token_protected=bool(self.config.web_access_token),
                max_call_seconds=self.config.web_max_call_seconds,
            ).encode("utf-8")
            return _http_response(HTTPStatus.OK, "text/html; charset=utf-8", page)

        if path == "/qr":
            room_id = (query.get("room", [""])[0] or "").strip() or None
            ext = (query.get("ext", [""])[0] or "").strip() or None
            share_url = self._build_share_url(request.headers, room_id=room_id, ext=ext)
            page = render_qr_html(
                share_url,
                list_hotlines(),
                token_protected=bool(self.config.web_access_token),
                room_id=room_id,
            ).encode("utf-8")
            return _http_response(HTTPStatus.OK, "text/html; charset=utf-8", page)

        if path == "/api/hotlines":
            payload = json.dumps([h.to_dict() for h in list_hotlines()]).encode("utf-8")
            return _http_response(HTTPStatus.OK, "application/json; charset=utf-8", payload)

        if path == "/health":
            payload = json.dumps(
                {
                    "status": "ok",
                    "active_web_calls": len(self._rooms),
                    "max_web_calls": self.config.web_max_concurrent_calls,
                }
            ).encode("utf-8")
            return _http_response(HTTPStatus.OK, "application/json; charset=utf-8", payload)

        return _http_response(
            HTTPStatus.NOT_FOUND,
            "application/json; charset=utf-8",
            b'{"error":"Not Found"}',
        )

    @staticmethod
    async def _send_json(ws: ServerConnection, data: dict[str, Any]) -> None:
        try:
            await ws.send(json.dumps(data))
        except ConnectionClosed:
            pass

    async def _broadcast_room_state(self, room: _CallRoom) -> None:
        payload = {
            "type": "room",
            "roomId": room.room_id,
            "extension": room.extension,
            "hotlineName": room.hotline_name,
            "participants": len(room.participants),
            "maxParticipants": MAX_PARTICIPANTS_PER_ROOM,
            "inviteUrl": room.invite_url,
            "qrSvg": room.qr_svg,
        }
        for p in list(room.participants.values()):
            await self._send_json(p.ws, payload)

    async def _room_tx_loop(self, room: _CallRoom) -> None:
        try:
            async for event in room.provider.receive_events():
                if room.stop_event.is_set():
                    break
                if isinstance(event, AudioChunk):
                    parts = list(room.participants.values())
                    if not parts:
                        break
                    if len(parts) == 1 and not room.ai_out_buf:
                        p = parts[0]
                        if event.sample_rate != p.announced_rate:
                            p.announced_rate = event.sample_rate
                            await self._send_json(
                                p.ws, {"type": "audio_format", "sampleRate": p.announced_rate}
                            )
                        try:
                            await p.ws.send(event.pcm16)
                        except ConnectionClosed:
                            p.leave_event.set()
                    else:
                        pcm_16k = resample_pcm16(
                            event.pcm16, event.sample_rate, WEB_INPUT_SAMPLE_RATE
                        )
                        room.ai_out_buf.extend(pcm_16k)
                        if len(room.ai_out_buf) > MAX_AI_BUFFER_BYTES:
                            del room.ai_out_buf[: len(room.ai_out_buf) - MAX_AI_BUFFER_BYTES]
                elif isinstance(event, Interrupt):
                    room.ai_out_buf.clear()
                    for p in list(room.participants.values()):
                        await self._send_json(p.ws, {"type": "interrupt", "reason": event.reason})
                elif isinstance(event, Transcript):
                    room.transcripts.append({"role": event.role, "text": event.text})
                    logger.info("[%s] %s: %s", room.room_id, event.role, event.text)
                elif isinstance(event, ToolCall):
                    for p in list(room.participants.values()):
                        await self._send_json(
                            p.ws,
                            {"type": "status", "state": "tool_call", "name": event.name},
                        )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Room %s provider stream ended: %s", room.room_id, exc)
        finally:
            room.stop_event.set()

    async def _room_mixer_loop(self, room: _CallRoom) -> None:
        """20ms mix-minus audio mixer active whenever 2+ people share a call room."""
        try:
            while not room.stop_event.is_set():
                await asyncio.sleep(0.02)
                parts = list(room.participants.values())
                if len(parts) < 2:
                    # Flush any remaining buffered AI audio back to the sole participant
                    if len(parts) == 1 and room.ai_out_buf:
                        p = parts[0]
                        chunk = bytes(room.ai_out_buf[:ROOM_FRAME_BYTES])
                        del room.ai_out_buf[: len(chunk)]
                        if p.announced_rate != WEB_INPUT_SAMPLE_RATE:
                            p.announced_rate = WEB_INPUT_SAMPLE_RATE
                            await self._send_json(
                                p.ws,
                                {"type": "audio_format", "sampleRate": WEB_INPUT_SAMPLE_RATE},
                            )
                        try:
                            await p.ws.send(chunk)
                        except ConnectionClosed:
                            p.leave_event.set()
                    continue

                # 1. Pop one 20ms frame (640B @ 16kHz) per participant
                frame_by_id: dict[str, bytes] = {}
                for p in parts:
                    if len(p.rx_buf) >= ROOM_FRAME_BYTES:
                        frame_by_id[p.participant_id] = bytes(p.rx_buf[:ROOM_FRAME_BYTES])
                        del p.rx_buf[:ROOM_FRAME_BYTES]
                    elif p.rx_buf:
                        raw = bytes(p.rx_buf)
                        p.rx_buf.clear()
                        frame_by_id[p.participant_id] = raw + b"\x00" * (
                            ROOM_FRAME_BYTES - len(raw)
                        )

                # 2. Send combined human audio to the shared AI session
                if frame_by_id:
                    combined_human = _mix_pcm16_frames(list(frame_by_id.values()))
                    try:
                        await room.provider.send_audio(combined_human, WEB_INPUT_SAMPLE_RATE)
                    except Exception as exc:
                        logger.debug("Room %s send_audio failed: %s", room.room_id, exc)

                # 3. Pop one 20ms AI audio frame if available
                ai_frame: bytes | None = None
                if len(room.ai_out_buf) >= ROOM_FRAME_BYTES:
                    ai_frame = bytes(room.ai_out_buf[:ROOM_FRAME_BYTES])
                    del room.ai_out_buf[:ROOM_FRAME_BYTES]
                elif room.ai_out_buf:
                    raw = bytes(room.ai_out_buf)
                    room.ai_out_buf.clear()
                    ai_frame = raw + b"\x00" * (ROOM_FRAME_BYTES - len(raw))

                # 4. Deliver mix-minus (other friends + AI) to each participant
                for p in parts:
                    out_frames = [
                        frame
                        for pid, frame in frame_by_id.items()
                        if pid != p.participant_id
                    ]
                    if ai_frame is not None:
                        out_frames.append(ai_frame)
                    if not out_frames:
                        continue
                    mixed_out = _mix_pcm16_frames(out_frames)
                    if p.announced_rate != WEB_INPUT_SAMPLE_RATE:
                        p.announced_rate = WEB_INPUT_SAMPLE_RATE
                        await self._send_json(
                            p.ws, {"type": "audio_format", "sampleRate": WEB_INPUT_SAMPLE_RATE}
                        )
                    try:
                        await p.ws.send(mixed_out)
                    except ConnectionClosed:
                        p.leave_event.set()
        except asyncio.CancelledError:
            raise

    async def _room_watchdog(self, room: _CallRoom) -> None:
        try:
            await asyncio.wait_for(room.stop_event.wait(), timeout=float(room.max_seconds))
        except TimeoutError:
            logger.info("Room %s reached max duration (%ds)", room.room_id, room.max_seconds)
            for p in list(room.participants.values()):
                await self._send_json(
                    p.ws,
                    {
                        "type": "status",
                        "state": "timeout",
                        "message": "Maximum call duration reached.",
                    },
                )
            room.stop_event.set()
        except asyncio.CancelledError:
            raise

    async def _close_room(self, room: _CallRoom) -> None:
        if room.closed:
            return
        room.closed = True
        room.stop_event.set()
        self._rooms.pop(room.room_id, None)

        tasks = [t for t in (room.tx_task, room.mixer_task, room.wd_task) if t is not None]
        for t in tasks:
            if not t.done():
                t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        try:
            await room.provider.close()
        except Exception as exc:
            logger.debug("Error closing provider for room %s: %s", room.room_id, exc)
        logger.info("Web call room %s ended (ext=%s)", room.room_id, room.extension)

    async def _ws_handler(self, ws: ServerConnection) -> None:
        req_path = ws.request.path if ws.request is not None else "/ws/call"
        req_headers = ws.request.headers if ws.request is not None else None
        query = parse_qs(urlsplit(req_path).query)
        ext = (query.get("ext", ["2001"])[0] or "2001").strip()
        token = (query.get("token", [""])[0] or "").strip()
        requested_room = (query.get("room", [""])[0] or "").strip()

        # 1. Access token check
        expected_token = self.config.web_access_token
        if expected_token and not secrets.compare_digest(token, expected_token):
            await self._send_json(
                ws, {"type": "error", "message": "Invalid or missing access token."}
            )
            await ws.close(WS_CLOSE_UNAUTHORIZED, "Unauthorized")
            return

        # 2. Join an existing live room OR create a new room
        room = self._rooms.get(requested_room) if requested_room else None
        created_new_room = False

        if room is not None and not room.closed:
            if len(room.participants) >= MAX_PARTICIPANTS_PER_ROOM:
                await self._send_json(
                    ws,
                    {
                        "type": "error",
                        "message": "This call room is full. Please try again shortly.",
                    },
                )
                await ws.close(WS_CLOSE_TOO_MANY_CALLS, "Room Full")
                return
        else:
            # Concurrent call cap check (counts active rooms)
            if len(self._rooms) >= self.config.web_max_concurrent_calls:
                await self._send_json(
                    ws,
                    {
                        "type": "error",
                        "message": "All web lines are currently busy. Please try again shortly.",
                    },
                )
                await ws.close(WS_CLOSE_TOO_MANY_CALLS, "Too Many Calls")
                return

            room_id = requested_room or secrets.token_hex(3)
            hotline, voice, instruction = resolve_extension_persona(ext, self.config)
            provider = self._provider_factory(ext, self.config)
            initial_out_rate = (
                WEB_INPUT_SAMPLE_RATE
                if hotline.provider == "echo"
                else 8000
                if hotline.provider == "tone"
                else 24000
            )
            invite_url = self._build_share_url(req_headers, room_id=room_id, ext=ext)
            qr_svg = generate_qr_svg(invite_url)

            room = _CallRoom(
                room_id=room_id,
                extension=ext,
                hotline_name=hotline.name,
                hotline_dict=hotline.to_dict(),
                provider=provider,
                initial_out_rate=initial_out_rate,
                max_seconds=self.config.web_max_call_seconds,
                invite_url=invite_url,
                qr_svg=qr_svg,
            )
            self._rooms[room_id] = room
            created_new_room = True

            session_cfg = SessionConfig(
                call_id=f"room-{room_id}",
                extension=ext,
                system_instruction=instruction,
                voice=voice,
                model=self.config.gemini_live_model,
                input_sample_rate=WEB_INPUT_SAMPLE_RATE,
                output_sample_rate=initial_out_rate,
                extra={"hotline_name": hotline.name, "transport": "web", "room_id": room_id},
            )
            try:
                await provider.connect(session_cfg)
            except Exception as exc:
                logger.warning("Room %s provider connect failed: %s", room_id, exc)
                self._rooms.pop(room_id, None)
                await self._send_json(ws, {"type": "error", "message": str(exc)})
                await ws.close(1011, "Provider connection failed")
                return

        participant_id = f"p-{secrets.token_hex(4)}"
        initial_rate = (
            room.initial_out_rate
            if len(room.participants) == 0
            else WEB_INPUT_SAMPLE_RATE
        )
        participant = _Participant(
            participant_id=participant_id,
            ws=ws,
            announced_rate=initial_rate,
        )
        room.participants[participant_id] = participant

        try:
            await self._send_json(
                ws,
                {
                    "type": "status",
                    "state": "connected",
                    "callId": room.room_id,
                    "roomId": room.room_id,
                    "extension": room.extension,
                    "hotline": room.hotline_dict,
                    "maxSeconds": room.max_seconds,
                    "participants": len(room.participants),
                    "maxParticipants": MAX_PARTICIPANTS_PER_ROOM,
                    "inviteUrl": room.invite_url,
                    "qrSvg": room.qr_svg,
                },
            )
            await self._send_json(ws, {"type": "audio_format", "sampleRate": initial_rate})

            if created_new_room:
                room.tx_task = asyncio.create_task(
                    self._room_tx_loop(room), name=f"room-tx-{room.room_id}"
                )
                room.mixer_task = asyncio.create_task(
                    self._room_mixer_loop(room), name=f"room-mix-{room.room_id}"
                )
                room.wd_task = asyncio.create_task(
                    self._room_watchdog(room), name=f"room-wd-{room.room_id}"
                )
            else:
                await self._broadcast_room_state(room)

            async def _rx_from_participant() -> None:
                try:
                    async for message in ws:
                        if room.stop_event.is_set() or participant.leave_event.is_set():
                            break
                        if isinstance(message, (bytes, bytearray)):
                            if len(room.participants) == 1:
                                await room.provider.send_audio(
                                    bytes(message), WEB_INPUT_SAMPLE_RATE
                                )
                            else:
                                participant.rx_buf.extend(message)
                                if len(participant.rx_buf) > ROOM_FRAME_BYTES * 10:
                                    del participant.rx_buf[
                                        : len(participant.rx_buf) - ROOM_FRAME_BYTES * 10
                                    ]
                        else:
                            try:
                                data = json.loads(message)
                            except ValueError:
                                continue
                            msg_type = data.get("type")
                            if msg_type == "dtmf":
                                digit = str(data.get("digit", ""))[:1]
                                if digit:
                                    participant.dtmf_digits.append(digit)
                                    logger.info(
                                        "Room %s (%s) DTMF key=%s",
                                        room.room_id,
                                        participant_id,
                                        digit,
                                    )
                                    await self._send_json(
                                        ws,
                                        {
                                            "type": "status",
                                            "state": "dtmf",
                                            "digit": digit,
                                            "message": f"Touch-tone {digit}",
                                        },
                                    )
                            elif msg_type == "hangup":
                                break
                except ConnectionClosed:
                    pass
                finally:
                    participant.leave_event.set()

            rx_task = asyncio.create_task(_rx_from_participant(), name=f"rx-{participant_id}")
            room_wait = asyncio.create_task(room.stop_event.wait())
            leave_wait = asyncio.create_task(participant.leave_event.wait())

            await asyncio.wait(
                {room_wait, leave_wait},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in (rx_task, room_wait, leave_wait):
                if not t.done():
                    t.cancel()
            await asyncio.gather(rx_task, room_wait, leave_wait, return_exceptions=True)

            duration = round(time.monotonic() - participant.joined_at, 1)
            await self._send_json(
                ws,
                {
                    "type": "summary",
                    "callId": room.room_id,
                    "roomId": room.room_id,
                    "extension": room.extension,
                    "hotlineName": room.hotline_name,
                    "durationSeconds": duration,
                    "dtmfDigits": "".join(participant.dtmf_digits),
                },
            )
            try:
                await ws.close(1000, "Call ended")
            except ConnectionClosed:
                pass
        finally:
            room.participants.pop(participant_id, None)
            if not room.participants:
                await self._close_room(room)
            elif not room.closed:
                await self._broadcast_room_state(room)

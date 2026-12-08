"""Pure-Python asyncio UDP SIP User Agent Server (UAS)."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .message import SIPMessage, build_response, parse_sip_message, serialize_sip_message
from .sdp import build_sdp_answer, parse_sdp

logger = logging.getLogger(__name__)

ALLOW_METHODS = "INVITE, ACK, BYE, CANCEL, OPTIONS"


class PortPool:
    """Manages allocation and release of local UDP RTP ports."""

    def __init__(self, port_min: int = 10000, port_max: int = 10100) -> None:
        if port_min > port_max:
            raise ValueError(f"port_min ({port_min}) must be <= port_max ({port_max})")
        self._port_min = port_min
        self._port_max = port_max
        self._available: list[int] = list(range(port_min, port_max + 1))
        self._in_use: set[int] = set()

    def allocate(self) -> int:
        if not self._available:
            raise RuntimeError(
                f"No free RTP ports in range {self._port_min}-{self._port_max}"
            )
        port = self._available.pop(0)
        self._in_use.add(port)
        return port

    def release(self, port: int) -> None:
        if port in self._in_use:
            self._in_use.remove(port)
            self._available.append(port)

    @property
    def in_use(self) -> frozenset[int]:
        return frozenset(self._in_use)

    @property
    def available_count(self) -> int:
        return len(self._available)


@dataclass(slots=True)
class SIPDialog:
    """Tracks an active SIP call dialog and its allocated RTP port."""

    call_id: str
    extension: str
    remote_sip_addr: tuple[str, int]
    local_rtp_port: int
    remote_rtp_addr: tuple[str, int]
    to_tag: str
    from_header: str
    to_header: str
    cseq: int
    invite_request: SIPMessage
    ok_response_bytes: bytes = b""
    state: str = "ringing"
    created_at: float = field(default_factory=time.monotonic)


CallStartCallback = Callable[[SIPDialog], Awaitable[None]]
CallEndCallback = Callable[[SIPDialog, str], Awaitable[None]]


class _SIPDatagramProtocol(asyncio.DatagramProtocol):
    def __init__(self, server: SIPServer) -> None:
        self._server = server

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self._server._on_datagram(data, addr)

    def error_received(self, exc: Exception) -> None:
        logger.warning("SIP UDP transport error: %s", exc)


class SIPServer:
    """Asyncio UDP SIP User Agent Server handling call setup and teardown."""

    def __init__(
        self,
        listen_host: str = "0.0.0.0",
        listen_port: int = 5070,
        advertise_ip: str = "127.0.0.1",
        rtp_port_min: int = 10000,
        rtp_port_max: int = 10100,
        on_call_started: CallStartCallback | None = None,
        on_call_ended: CallEndCallback | None = None,
    ) -> None:
        self.listen_host = listen_host
        self.listen_port = listen_port
        self.advertise_ip = advertise_ip
        self.port_pool = PortPool(rtp_port_min, rtp_port_max)
        self.on_call_started = on_call_started
        self.on_call_ended = on_call_ended

        self._transport: asyncio.DatagramTransport | None = None
        self._dialogs: dict[str, SIPDialog] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._bound_port: int = listen_port

    @property
    def bound_port(self) -> int:
        return self._bound_port

    @property
    def active_dialogs(self) -> dict[str, SIPDialog]:
        return dict(self._dialogs)

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _SIPDatagramProtocol(self),
            local_addr=(self.listen_host, self.listen_port),
        )
        self._transport = transport
        sockname = transport.get_extra_info("sockname")
        if sockname:
            self._bound_port = int(sockname[1])
        logger.info(
            "SIP UAS listening on udp://%s:%d (advertising %s)",
            self.listen_host,
            self._bound_port,
            self.advertise_ip,
        )

    async def stop(self) -> None:
        for call_id in list(self._dialogs):
            await self._teardown_dialog(call_id, reason="shutdown")

        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()

        if self._transport is not None:
            self._transport.close()
            self._transport = None
        logger.info("SIP UAS stopped")

    def _send(self, payload: bytes, addr: tuple[str, int]) -> None:
        if self._transport is not None:
            self._transport.sendto(payload, addr)

    def _send_message(self, msg: SIPMessage, addr: tuple[str, int]) -> None:
        self._send(serialize_sip_message(msg), addr)

    def _on_datagram(self, data: bytes, addr: tuple[str, int]) -> None:
        # Ignore empty UDP keepalive CRLF packets
        if not data.strip():
            return
        try:
            msg = parse_sip_message(data)
        except ValueError as exc:
            logger.debug("Ignoring malformed SIP packet from %s: %s", addr, exc)
            return

        task = asyncio.create_task(self._dispatch(msg, addr))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _dispatch(self, msg: SIPMessage, addr: tuple[str, int]) -> None:
        if not msg.is_request:
            # Responses (e.g. 200 OK to our BYE) are logged and ignored.
            logger.debug(
                "Received SIP response %d %s for Call-ID=%s",
                msg.status_code,
                msg.reason,
                msg.call_id,
            )
            return

        method = msg.method
        if method == "OPTIONS":
            self._handle_options(msg, addr)
        elif method == "INVITE":
            await self._handle_invite(msg, addr)
        elif method == "ACK":
            self._handle_ack(msg)
        elif method == "BYE":
            await self._handle_bye(msg, addr)
        elif method == "CANCEL":
            await self._handle_cancel(msg, addr)
        else:
            resp = build_response(
                msg,
                405,
                "Method Not Allowed",
                extra_headers=[("Allow", ALLOW_METHODS)],
            )
            self._send_message(resp, addr)

    def _handle_options(self, req: SIPMessage, addr: tuple[str, int]) -> None:
        resp = build_response(
            req,
            200,
            "OK",
            contact=f"<sip:sip-to-ai@{self.advertise_ip}:{self._bound_port}>",
            extra_headers=[
                ("Allow", ALLOW_METHODS),
                ("Accept", "application/sdp"),
            ],
        )
        self._send_message(resp, addr)

    async def _handle_invite(self, req: SIPMessage, addr: tuple[str, int]) -> None:
        call_id = req.call_id
        if not call_id:
            self._send_message(build_response(req, 400, "Bad Request"), addr)
            return

        # Retransmitted INVITE for an already active dialog: resend cached 200 OK
        existing = self._dialogs.get(call_id)
        if existing is not None:
            if existing.ok_response_bytes:
                self._send(existing.ok_response_bytes, addr)
            return

        extension = req.extract_extension()
        try:
            offer = parse_sdp(req.body)
        except ValueError as exc:
            logger.warning("Rejecting INVITE Call-ID=%s: %s", call_id, exc)
            self._send_message(build_response(req, 488, "Not Acceptable Here"), addr)
            return

        if not offer.has_pcmu:
            logger.warning("Rejecting INVITE Call-ID=%s: PCMU/8000 not offered", call_id)
            self._send_message(build_response(req, 488, "Not Acceptable Here"), addr)
            return

        try:
            local_rtp_port = self.port_pool.allocate()
        except RuntimeError:
            logger.error("RTP port pool exhausted; rejecting Call-ID=%s", call_id)
            self._send_message(build_response(req, 503, "Service Unavailable"), addr)
            return

        to_tag = secrets.token_hex(6)
        cseq_num, _ = req.cseq_parts

        # 100 Trying & 180 Ringing
        self._send_message(build_response(req, 100, "Trying"), addr)
        self._send_message(build_response(req, 180, "Ringing", to_tag=to_tag), addr)

        to_header_tagged = req.to_header
        if ";tag=" not in to_header_tagged.lower():
            to_header_tagged = f"{to_header_tagged};tag={to_tag}"

        dialog = SIPDialog(
            call_id=call_id,
            extension=extension,
            remote_sip_addr=addr,
            local_rtp_port=local_rtp_port,
            remote_rtp_addr=(offer.remote_ip, offer.remote_port),
            to_tag=to_tag,
            from_header=req.from_header,
            to_header=to_header_tagged,
            cseq=cseq_num,
            invite_request=req,
        )
        self._dialogs[call_id] = dialog

        try:
            if self.on_call_started is not None:
                await self.on_call_started(dialog)
        except Exception as exc:
            logger.exception("Failed to start call session for Call-ID=%s: %s", call_id, exc)
            self._dialogs.pop(call_id, None)
            self.port_pool.release(local_rtp_port)
            self._send_message(
                build_response(req, 500, "Internal Server Error", to_tag=to_tag),
                addr,
            )
            return

        sdp_answer = build_sdp_answer(
            self.advertise_ip,
            local_rtp_port,
            ptime=20,
            telephone_event_pt=offer.telephone_event_pt,
        )
        contact_user = extension or "sip-to-ai"
        ok_resp = build_response(
            req,
            200,
            "OK",
            to_tag=to_tag,
            contact=f"<sip:{contact_user}@{self.advertise_ip}:{self._bound_port}>",
            content_type="application/sdp",
            body=sdp_answer,
            extra_headers=[("Allow", ALLOW_METHODS)],
        )
        ok_bytes = serialize_sip_message(ok_resp)
        dialog.ok_response_bytes = ok_bytes
        dialog.state = "answered"
        self._send(ok_bytes, addr)
        logger.info(
            "Answered INVITE Call-ID=%s ext=%s local_rtp=%d remote_rtp=%s:%d",
            call_id,
            extension,
            local_rtp_port,
            offer.remote_ip,
            offer.remote_port,
        )

    def _handle_ack(self, req: SIPMessage) -> None:
        dialog = self._dialogs.get(req.call_id)
        if dialog is not None:
            dialog.state = "confirmed"
            logger.debug("Confirmed ACK for Call-ID=%s", req.call_id)

    async def _handle_bye(self, req: SIPMessage, addr: tuple[str, int]) -> None:
        call_id = req.call_id
        dialog = self._dialogs.get(call_id)
        if dialog is None:
            self._send_message(
                build_response(req, 481, "Call/Transaction Does Not Exist"), addr
            )
            return

        self._send_message(build_response(req, 200, "OK", to_tag=dialog.to_tag), addr)
        await self._teardown_dialog(call_id, reason="bye")

    async def _handle_cancel(self, req: SIPMessage, addr: tuple[str, int]) -> None:
        call_id = req.call_id
        dialog = self._dialogs.get(call_id)
        if dialog is None:
            self._send_message(
                build_response(req, 481, "Call/Transaction Does Not Exist"), addr
            )
            return

        self._send_message(build_response(req, 200, "OK", to_tag=dialog.to_tag), addr)
        terminated = build_response(
            dialog.invite_request, 487, "Request Terminated", to_tag=dialog.to_tag
        )
        self._send_message(terminated, dialog.remote_sip_addr)
        await self._teardown_dialog(call_id, reason="cancel")

    async def hangup(self, call_id: str, reason: str = "local_hangup") -> None:
        """Initiate call teardown from the bridge side and release RTP port."""
        dialog = self._dialogs.get(call_id)
        if dialog is None:
            return
        branch = f"z9hG4bK{secrets.token_hex(6)}"
        remote_ip, remote_port = dialog.remote_sip_addr
        bye_req = SIPMessage(
            is_request=True,
            method="BYE",
            uri=f"sip:{remote_ip}:{remote_port}",
            headers=[
                ("Via", f"SIP/2.0/UDP {self.advertise_ip}:{self._bound_port};branch={branch}"),
                ("From", dialog.to_header),
                ("To", dialog.from_header),
                ("Call-ID", dialog.call_id),
                ("CSeq", f"{dialog.cseq + 1} BYE"),
                ("Max-Forwards", "70"),
                ("User-Agent", "sip-to-ai/0.1"),
            ],
        )
        self._send_message(bye_req, dialog.remote_sip_addr)
        await self._teardown_dialog(call_id, reason=reason)

    async def _teardown_dialog(self, call_id: str, reason: str) -> None:
        dialog = self._dialogs.pop(call_id, None)
        if dialog is None:
            return
        dialog.state = "terminated"
        try:
            if self.on_call_ended is not None:
                await self.on_call_ended(dialog, reason)
        except Exception as exc:
            logger.exception("Error in on_call_ended for Call-ID=%s: %s", call_id, exc)
        finally:
            self.port_pool.release(dialog.local_rtp_port)
            logger.info(
                "Ended Call-ID=%s (%s); released RTP port %d",
                call_id,
                reason,
                dialog.local_rtp_port,
            )

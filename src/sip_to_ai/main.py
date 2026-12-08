"""CLI and runtime entrypoint for the sip-to-ai bridge."""

from __future__ import annotations

import asyncio
import logging
import signal

from sip_to_ai.config import Config
from sip_to_ai.session import CallSession, ProviderFactory, create_provider_for_extension
from sip_to_ai.sip import SIPDialog, SIPServer
from sip_to_ai.web import WebDialerServer

logger = logging.getLogger(__name__)


class SIPToAIBridge:
    """Coordinates the SIP UAS, per-call CallSessions, and optional Web QR Dialer."""

    def __init__(
        self,
        config: Config,
        *,
        provider_factory: ProviderFactory = create_provider_for_extension,
    ) -> None:
        self.config = config
        self._provider_factory = provider_factory
        self.sessions: dict[str, CallSession] = {}
        self.sip_server = SIPServer(
            listen_host=config.sip_listen_host,
            listen_port=config.sip_listen_port,
            advertise_ip=config.resolved_advertise_ip(),
            rtp_port_min=config.rtp_port_min,
            rtp_port_max=config.rtp_port_max,
            on_call_started=self._on_call_started,
            on_call_ended=self._on_call_ended,
        )
        self.web_server: WebDialerServer | None = (
            WebDialerServer(config, provider_factory=provider_factory)
            if config.web_enabled
            else None
        )

    async def _on_call_started(self, dialog: SIPDialog) -> None:
        provider = self._provider_factory(dialog.extension, self.config)
        session = CallSession(dialog=dialog, config=self.config, provider=provider)
        await session.start()
        self.sessions[dialog.call_id] = session

    async def _on_call_ended(self, dialog: SIPDialog, reason: str) -> None:
        session = self.sessions.pop(dialog.call_id, None)
        if session is not None:
            await session.stop()

    async def start(self) -> None:
        await self.sip_server.start()
        if self.web_server is not None:
            try:
                await self.web_server.start()
            except Exception:
                await self.sip_server.stop()
                raise

    async def stop(self) -> None:
        if self.web_server is not None:
            await self.web_server.stop()
        await self.sip_server.stop()
        for call_id in list(self.sessions):
            session = self.sessions.pop(call_id, None)
            if session is not None:
                await session.stop()


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


async def run_bridge(config: Config | None = None) -> None:
    cfg = Config.from_env() if config is None else config
    configure_logging(cfg.log_level)

    bridge = SIPToAIBridge(cfg)
    await bridge.start()

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    web_info = (
        f"http://{cfg.web_host}:{bridge.web_server.bound_port}"
        if bridge.web_server is not None
        else "disabled"
    )
    logger.info(
        "sip-to-ai ready (provider=%s, sip=%s:%d, rtp=%d-%d, web=%s)",
        cfg.ai_provider,
        cfg.sip_listen_host,
        bridge.sip_server.bound_port,
        cfg.rtp_port_min,
        cfg.rtp_port_max,
        web_info,
    )
    try:
        await stop_event.wait()
    finally:
        await bridge.stop()


def main() -> None:
    try:
        asyncio.run(run_bridge())
    except KeyboardInterrupt:
        pass

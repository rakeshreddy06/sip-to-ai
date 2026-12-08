"""Call session orchestration wiring SIP dialogs, RTP media, and VoiceProviders."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from sip_to_ai.ai import (
    AudioChunk,
    EchoProvider,
    GeminiLiveProvider,
    Interrupt,
    SessionConfig,
    ToneProvider,
    ToolCall,
    Transcript,
    VoiceProvider,
)
from sip_to_ai.config import Config
from sip_to_ai.features.hotlines import Hotline, get_hotline, resolve_hotline
from sip_to_ai.rtp import RTPTransport
from sip_to_ai.sip import SIPDialog

logger = logging.getLogger(__name__)

ProviderFactory = Callable[[str, Config], VoiceProvider]


def resolve_extension_persona(extension: str, config: Config) -> tuple[Hotline, str, str]:
    """Resolve the hotline, voice name, and system instruction for an extension.

    Known AI personas (2001 Trivia, 2002 Brutally Roast You, 2003 Lover) always
    use their dedicated voice and prompt. Unknown extensions fall back to 2001
    with config overrides.
    """
    ext = (extension or "").strip()
    hotline = get_hotline(ext)
    if hotline is None:
        fallback = resolve_hotline("2001")
        return (
            fallback,
            config.gemini_live_voice or fallback.voice,
            config.gemini_system_instruction or fallback.system_instruction,
        )

    return (
        hotline,
        hotline.voice or config.gemini_live_voice,
        hotline.system_instruction or config.gemini_system_instruction,
    )


def create_provider_for_extension(extension: str, config: Config) -> VoiceProvider:
    """Route dialed extension to the appropriate VoiceProvider and hotline persona."""
    hotline, voice, instruction = resolve_extension_persona(extension, config)
    ext = (extension or "").strip()

    if hotline.provider == "echo" and ext == hotline.extension:
        return EchoProvider()
    if hotline.provider == "tone" and ext == hotline.extension:
        return ToneProvider()

    provider_name = config.ai_provider.lower()
    if provider_name == "echo":
        return EchoProvider()
    if provider_name == "tone":
        return ToneProvider()
    if provider_name == "gemini":
        return GeminiLiveProvider(
            api_key=config.gemini_api_key,
            model=config.gemini_live_model,
            voice=voice,
            system_instruction=instruction,
        )
    raise ValueError(f"Unsupported AI provider: {provider_name!r}")


class CallSession:
    """Full-duplex bridge between one SIP call's RTP stream and a VoiceProvider."""

    def __init__(
        self,
        dialog: SIPDialog,
        config: Config,
        provider: VoiceProvider,
    ) -> None:
        self.dialog = dialog
        self.config = config
        self.provider = provider
        self.rtp = RTPTransport(
            local_host=config.sip_listen_host,
            local_port=dialog.local_rtp_port,
            remote_addr=dialog.remote_rtp_addr,
            on_audio=self._on_inbound_audio,
        )
        self._event_task: asyncio.Task[None] | None = None
        self._stopped = False

    async def start(self) -> None:
        hotline, voice, instruction = resolve_extension_persona(
            self.dialog.extension, self.config
        )
        session_cfg = SessionConfig(
            call_id=self.dialog.call_id,
            extension=self.dialog.extension,
            system_instruction=instruction,
            voice=voice,
            model=self.config.gemini_live_model,
            extra={"hotline_name": hotline.name},
        )
        try:
            await self.provider.connect(session_cfg)
            await self.rtp.start()
        except Exception:
            await self.stop()
            raise

        self._event_task = asyncio.create_task(
            self._consume_provider_events(),
            name=f"provider-events-{self.dialog.call_id}",
        )
        logger.info(
            "CallSession started call_id=%s ext=%s hotline=%r provider=%s voice=%s",
            self.dialog.call_id,
            self.dialog.extension,
            hotline.name,
            type(self.provider).__name__,
            voice or "-",
        )

    async def _on_inbound_audio(self, pcm16: bytes, sample_rate: int) -> None:
        if self._stopped:
            return
        try:
            await self.provider.send_audio(pcm16, sample_rate)
        except Exception as exc:
            logger.warning(
                "Error sending inbound audio to provider (call_id=%s): %s",
                self.dialog.call_id,
                exc,
            )

    async def _consume_provider_events(self) -> None:
        try:
            async for event in self.provider.receive_events():
                if self._stopped:
                    break
                if isinstance(event, AudioChunk):
                    self.rtp.send_pcm16(event.pcm16, sample_rate=event.sample_rate)
                elif isinstance(event, Interrupt):
                    dropped = self.rtp.flush_outbound()
                    logger.debug(
                        "Barge-in interrupt (call_id=%s, reason=%s): flushed %d outbound bytes",
                        self.dialog.call_id,
                        event.reason,
                        dropped,
                    )
                elif isinstance(event, Transcript):
                    logger.info(
                        "[%s] %s: %s",
                        self.dialog.call_id,
                        event.role,
                        event.text,
                    )
                elif isinstance(event, ToolCall):
                    logger.info(
                        "[%s] tool_call %s(%s)",
                        self.dialog.call_id,
                        event.name,
                        event.arguments,
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Provider event loop exited with error (call_id=%s): %s",
                self.dialog.call_id,
                exc,
            )

    async def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True

        if self._event_task is not None:
            self._event_task.cancel()
            try:
                await self._event_task
            except asyncio.CancelledError:
                pass
            self._event_task = None

        try:
            await self.rtp.stop()
        finally:
            try:
                await self.provider.close()
            except Exception as exc:
                logger.debug("Error closing provider (call_id=%s): %s", self.dialog.call_id, exc)
        logger.info(
            "CallSession stopped call_id=%s rx_pkts=%d tx_pkts=%d",
            self.dialog.call_id,
            self.rtp.packets_received,
            self.rtp.packets_sent,
        )

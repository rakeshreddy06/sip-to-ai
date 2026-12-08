"""Gemini Multimodal Live WebSocket VoiceProvider implementation."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from typing import Any

from sip_to_ai.rtp.codec import resample_pcm16

from .base import AudioChunk, Interrupt, ProviderEvent, SessionConfig, ToolCall, Transcript

logger = logging.getLogger(__name__)

GEMINI_LIVE_WS_BASE = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
GEMINI_INPUT_SAMPLE_RATE = 16000
GEMINI_OUTPUT_SAMPLE_RATE = 24000

_RATE_RE = re.compile(r"rate=(\d+)", re.IGNORECASE)


def _parse_pcm_sample_rate(mime_type: str, default: int = GEMINI_OUTPUT_SAMPLE_RATE) -> int:
    match = _RATE_RE.search(mime_type or "")
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            pass
    return default


def _normalize_model_name(model: str) -> str:
    cleaned = model.strip()
    if not cleaned:
        cleaned = "gemini-2.5-flash-native-audio-preview-12-2025"
    if not cleaned.startswith("models/"):
        return f"models/{cleaned}"
    return cleaned


class GeminiLiveError(RuntimeError):
    """Raised when Gemini Live configuration or handshake fails."""


class GeminiLiveProvider:
    """Streams bidirectional audio over the Gemini Multimodal Live WebSocket API."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-2.5-flash-native-audio-preview-12-2025",
        voice: str = "Aoede",
        system_instruction: str = "",
        *,
        setup_timeout: float = 15.0,
        ws_connect: Callable[..., Any] | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.model = model
        self.voice = voice
        self.system_instruction = system_instruction
        self.setup_timeout = setup_timeout
        self._ws_connect = ws_connect

        self._ws: Any = None
        self._closed = False
        self._connected = False
        self._pending_messages: list[dict[str, Any]] = []

    def _build_ws_url(self) -> str:
        return f"{GEMINI_LIVE_WS_BASE}?key={self.api_key}"

    def _build_setup_payload(self, session_config: SessionConfig) -> dict[str, Any]:
        model_name = _normalize_model_name(session_config.model or self.model)
        voice_name = session_config.voice or self.voice or "Aoede"
        instruction = session_config.system_instruction or self.system_instruction

        setup: dict[str, Any] = {
            "model": model_name,
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {
                            "voiceName": voice_name,
                        }
                    }
                },
            },
        }
        if instruction:
            setup["systemInstruction"] = {
                "parts": [{"text": instruction}],
            }
        return {"setup": setup}

    async def connect(self, session_config: SessionConfig) -> None:
        if not self.api_key:
            raise GeminiLiveError(
                "GEMINI_API_KEY is missing. Set GEMINI_API_KEY in your environment "
                "or .env file, or dial extension 2000 for zero-key Echo mode."
            )

        ws_connect = self._ws_connect
        if ws_connect is None:
            try:
                import websockets
            except ImportError as exc:
                raise GeminiLiveError(
                    "The 'websockets' package is required for GeminiLiveProvider. "
                    "Install with: pip install 'sip-to-ai[realtime]'"
                ) from exc
            ws_connect = websockets.connect

        self._closed = False
        self._pending_messages.clear()

        url = self._build_ws_url()
        self._ws = await ws_connect(url, max_size=None)

        setup_payload = self._build_setup_payload(session_config)
        await self._ws.send(json.dumps(setup_payload))

        # Wait for setupComplete from server
        await asyncio.wait_for(self._wait_for_setup_complete(), timeout=self.setup_timeout)
        self._connected = True
        logger.info(
            "Gemini Live connected (call_id=%s, model=%s, voice=%s)",
            session_config.call_id,
            setup_payload["setup"]["model"],
            session_config.voice or self.voice,
        )

    async def _wait_for_setup_complete(self) -> None:
        assert self._ws is not None
        while True:
            raw = await self._ws.recv()
            msg = self._decode_json_frame(raw)
            if "setupComplete" in msg:
                return
            if "error" in msg:
                raise GeminiLiveError(f"Gemini Live setup error: {msg['error']}")
            self._pending_messages.append(msg)

    @staticmethod
    def _decode_json_frame(raw: str | bytes | bytearray) -> dict[str, Any]:
        text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            return {}
        return parsed

    async def send_audio(self, pcm16_bytes: bytes, sample_rate: int) -> None:
        if self._closed or not self._connected or self._ws is None or not pcm16_bytes:
            return

        if sample_rate != GEMINI_INPUT_SAMPLE_RATE:
            pcm16_bytes = resample_pcm16(pcm16_bytes, sample_rate, GEMINI_INPUT_SAMPLE_RATE)

        payload = {
            "realtimeInput": {
                "mediaChunks": [
                    {
                        "mimeType": f"audio/pcm;rate={GEMINI_INPUT_SAMPLE_RATE}",
                        "data": base64.b64encode(pcm16_bytes).decode("ascii"),
                    }
                ]
            }
        }
        await self._ws.send(json.dumps(payload))

    def _extract_events(self, msg: dict[str, Any]) -> list[ProviderEvent]:
        events: list[ProviderEvent] = []

        server_content = msg.get("serverContent")
        if isinstance(server_content, dict):
            if server_content.get("interrupted"):
                events.append(Interrupt(reason="barge_in"))

            turn_complete = bool(server_content.get("turnComplete", False))
            model_turn = server_content.get("modelTurn")
            if isinstance(model_turn, dict):
                parts = model_turn.get("parts") or []
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    inline_data = part.get("inlineData")
                    if isinstance(inline_data, dict):
                        b64_data = inline_data.get("data")
                        mime_type = str(inline_data.get("mimeType", ""))
                        if b64_data and (not mime_type or mime_type.lower().startswith("audio/pcm")):
                            raw_audio = base64.b64decode(b64_data)
                            rate = _parse_pcm_sample_rate(mime_type, GEMINI_OUTPUT_SAMPLE_RATE)
                            if raw_audio:
                                events.append(AudioChunk(pcm16=raw_audio, sample_rate=rate))
                    text = part.get("text")
                    if isinstance(text, str) and text:
                        events.append(
                            Transcript(role="assistant", text=text, is_final=turn_complete)
                        )

            out_tx = server_content.get("outputTranscription")
            if isinstance(out_tx, dict) and out_tx.get("text"):
                events.append(
                    Transcript(
                        role="assistant",
                        text=str(out_tx["text"]),
                        is_final=turn_complete,
                    )
                )

            in_tx = server_content.get("inputTranscription")
            if isinstance(in_tx, dict) and in_tx.get("text"):
                events.append(
                    Transcript(role="user", text=str(in_tx["text"]), is_final=True)
                )

        tool_call = msg.get("toolCall")
        if isinstance(tool_call, dict):
            for fc in tool_call.get("functionCalls") or []:
                if isinstance(fc, dict) and fc.get("name"):
                    events.append(
                        ToolCall(
                            call_id=str(fc.get("id", "")),
                            name=str(fc["name"]),
                            arguments=dict(fc.get("args") or {}),
                        )
                    )

        return events

    async def receive_events(self) -> AsyncIterator[ProviderEvent]:
        if self._ws is None:
            return

        while self._pending_messages and not self._closed:
            queued = self._pending_messages.pop(0)
            for event in self._extract_events(queued):
                yield event

        try:
            async for raw in self._ws:
                if self._closed:
                    break
                try:
                    msg = self._decode_json_frame(raw)
                except (ValueError, UnicodeDecodeError) as exc:
                    logger.warning("Ignoring malformed Gemini Live frame: %s", exc)
                    continue
                for event in self._extract_events(msg):
                    yield event
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not self._closed:
                logger.warning("Gemini Live WebSocket receive loop ended: %s", exc)

    async def close(self) -> None:
        self._closed = True
        self._connected = False
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

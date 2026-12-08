"""Unit tests for Config, extension routing, Echo/Tone providers, and GeminiLiveProvider."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

import pytest

from sip_to_ai.ai import (
    AudioChunk,
    EchoProvider,
    GeminiLiveError,
    GeminiLiveProvider,
    Interrupt,
    SessionConfig,
    ToneProvider,
    Transcript,
)
from sip_to_ai.config import Config
from sip_to_ai.session import CallSession, create_provider_for_extension
from sip_to_ai.sip import SIPDialog, SIPMessage


class _FakeWebSocket:
    """In-memory mock matching the websockets client protocol."""

    def __init__(self, incoming: list[str | bytes]) -> None:
        self.sent: list[str] = []
        self._incoming: asyncio.Queue[str | bytes | None] = asyncio.Queue()
        for item in incoming:
            self._incoming.put_nowait(item)
        self.closed = False

    def push(self, item: str | bytes | None) -> None:
        self._incoming.put_nowait(item)

    async def send(self, data: str) -> None:
        self.sent.append(data)

    async def recv(self) -> str | bytes:
        item = await self._incoming.get()
        if item is None:
            raise RuntimeError("WebSocket closed")
        return item

    def __aiter__(self):
        return self

    async def __anext__(self) -> str | bytes:
        item = await self._incoming.get()
        if item is None:
            raise StopAsyncIteration
        return item

    async def close(self) -> None:
        self.closed = True
        self._incoming.put_nowait(None)


def test_config_from_env_defaults_and_routing():
    cfg = Config.from_env({})
    assert cfg.sip_listen_host == "0.0.0.0"
    assert cfg.sip_listen_port == 5070
    assert cfg.rtp_port_min == 10000
    assert cfg.rtp_port_max == 10100
    assert cfg.ai_provider == "gemini"
    assert cfg.gemini_live_model == "gemini-2.5-flash-native-audio-preview-12-2025"
    assert cfg.gemini_live_voice == "Aoede"

    assert isinstance(create_provider_for_extension("2000", cfg), EchoProvider)
    assert isinstance(create_provider_for_extension("2009", cfg), ToneProvider)
    assert isinstance(create_provider_for_extension("2001", cfg), GeminiLiveProvider)
    assert isinstance(create_provider_for_extension("9999", cfg), GeminiLiveProvider)

    echo_cfg = Config.from_env({"AI_PROVIDER": "echo"})
    assert isinstance(create_provider_for_extension("2001", echo_cfg), EchoProvider)


async def test_echo_and_tone_providers():
    echo = EchoProvider()
    await echo.connect(SessionConfig(call_id="c-echo", extension="2000"))
    await echo.send_audio(b"\x01\x02" * 160, 8000)

    received: list[Any] = []
    async for event in echo.receive_events():
        received.append(event)
        await echo.close()

    assert len(received) == 1
    assert isinstance(received[0], AudioChunk)
    assert received[0].sample_rate == 8000
    assert received[0].pcm16 == b"\x01\x02" * 160

    tone = ToneProvider(frequency_hz=440.0, sample_rate=8000)
    await tone.connect(SessionConfig(call_id="c-tone", extension="2009"))
    chunks: list[AudioChunk] = []
    async for event in tone.receive_events():
        assert isinstance(event, AudioChunk)
        chunks.append(event)
        if len(chunks) >= 2:
            await tone.close()
    assert len(chunks) == 2
    assert all(len(c.pcm16) == 320 and c.sample_rate == 8000 for c in chunks)
    assert any(b != 0 for b in chunks[0].pcm16)


async def test_gemini_live_missing_api_key_fails_gracefully():
    provider = GeminiLiveProvider(api_key="")
    with pytest.raises(GeminiLiveError, match="GEMINI_API_KEY"):
        await provider.connect(SessionConfig(call_id="c-nokey", extension="2001"))


async def test_gemini_live_setup_stream_audio_and_interrupt():
    reply_pcm_24k = b"\x10\x00\x20\x00\x30\x00" * 80  # 240 samples @ 24 kHz
    fake_ws = _FakeWebSocket(
        incoming=[
            json.dumps({"setupComplete": {}}),
            # Simulate binary JSON frame from Gemini Live containing 24 kHz audio
            json.dumps(
                {
                    "serverContent": {
                        "modelTurn": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/pcm;rate=24000",
                                        "data": base64.b64encode(reply_pcm_24k).decode("ascii"),
                                    }
                                }
                            ]
                        },
                        "outputTranscription": {"text": "Hello caller!"},
                    }
                }
            ).encode("utf-8"),
            # Simulate barge-in interrupt
            json.dumps({"serverContent": {"interrupted": True}}),
            None,
        ]
    )

    captured_url: list[str] = []

    async def fake_connect(url: str, **kwargs: Any) -> _FakeWebSocket:
        captured_url.append(url)
        return fake_ws

    provider = GeminiLiveProvider(
        api_key="test-secret-key",
        model="gemini-2.5-flash-native-audio-preview-12-2025",
        voice="Aoede",
        system_instruction="Be concise.",
        ws_connect=fake_connect,
    )

    await provider.connect(
        SessionConfig(
            call_id="c-gemini",
            extension="2001",
            system_instruction="Be concise.",
            voice="Aoede",
            model="gemini-2.5-flash-native-audio-preview-12-2025",
        )
    )

    # Verify URL and setup payload
    assert len(captured_url) == 1
    assert "BidiGenerateContent?key=test-secret-key" in captured_url[0]

    setup_msg = json.loads(fake_ws.sent[0])
    assert setup_msg["setup"]["model"] == "models/gemini-2.5-flash-native-audio-preview-12-2025"
    assert setup_msg["setup"]["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert (
        setup_msg["setup"]["generationConfig"]["speechConfig"]["voiceConfig"][
            "prebuiltVoiceConfig"
        ]["voiceName"]
        == "Aoede"
    )
    assert setup_msg["setup"]["systemInstruction"]["parts"][0]["text"] == "Be concise."

    # Send 20 ms of 8 kHz PCM16 -> must resample to 16 kHz (640 bytes)
    in_pcm_8k = b"\x00\x01" * 160
    await provider.send_audio(in_pcm_8k, sample_rate=8000)

    audio_msg = json.loads(fake_ws.sent[1])
    chunk = audio_msg["realtimeInput"]["mediaChunks"][0]
    assert chunk["mimeType"] == "audio/pcm;rate=16000"
    decoded_sent = base64.b64decode(chunk["data"])
    assert len(decoded_sent) == 640

    # Consume server events
    events = [event async for event in provider.receive_events()]
    await provider.close()

    assert len(events) == 3
    assert isinstance(events[0], AudioChunk)
    assert events[0].sample_rate == 24000
    assert events[0].pcm16 == reply_pcm_24k
    assert isinstance(events[1], Transcript)
    assert events[1].text == "Hello caller!"
    assert isinstance(events[2], Interrupt)
    assert fake_ws.closed is True


async def test_call_session_flushes_rtp_on_interrupt():
    """Verify CallSession triggers RTP flush_outbound() when provider emits Interrupt."""

    class _BargeInProvider:
        def __init__(self) -> None:
            self.queue: asyncio.Queue[Any] = asyncio.Queue()

        async def connect(self, session_config: SessionConfig) -> None:
            pass

        async def send_audio(self, pcm16_bytes: bytes, sample_rate: int) -> None:
            pass

        async def receive_events(self):
            while True:
                item = await self.queue.get()
                if item is None:
                    break
                yield item

        async def close(self) -> None:
            self.queue.put_nowait(None)

    cfg = Config.from_env({"SIP_LISTEN_HOST": "127.0.0.1", "AI_PROVIDER": "echo"})
    dialog = SIPDialog(
        call_id="c-barge",
        extension="2001",
        remote_sip_addr=("127.0.0.1", 5060),
        local_rtp_port=0,
        remote_rtp_addr=("127.0.0.1", 19999),
        to_tag="t1",
        from_header="<sip:1001@127.0.0.1>;tag=f1",
        to_header="<sip:2001@127.0.0.1>;tag=t1",
        cseq=1,
        invite_request=SIPMessage(is_request=True, method="INVITE", uri="sip:2001@127.0.0.1"),
    )
    provider = _BargeInProvider()
    session = CallSession(dialog=dialog, config=cfg, provider=provider)
    await session.start()
    try:
        # Queue 200 ms of 24 kHz audio (10 RTP frames)
        provider.queue.put_nowait(AudioChunk(pcm16=b"\x00\x05" * 4800, sample_rate=24000))
        await asyncio.sleep(0.03)
        assert session.rtp.outbound_buffered_bytes > 0

        # Emit Interrupt -> outbound buffer must flush immediately
        provider.queue.put_nowait(Interrupt(reason="barge_in"))
        await asyncio.sleep(0.03)
        assert session.rtp.outbound_buffered_bytes == 0
        assert session.rtp.bytes_flushed > 0
    finally:
        await session.stop()

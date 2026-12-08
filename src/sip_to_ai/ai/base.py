"""VoiceProvider protocol and shared event/config data models."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class SessionConfig:
    """Per-call configuration passed to a VoiceProvider on connect()."""

    call_id: str
    extension: str = ""
    system_instruction: str = ""
    voice: str = "Aoede"
    model: str = ""
    input_sample_rate: int = 8000
    output_sample_rate: int = 8000
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """Signed 16-bit little-endian mono PCM audio emitted by a provider."""

    pcm16: bytes
    sample_rate: int


@dataclass(frozen=True, slots=True)
class Interrupt:
    """Signals that the caller barged in and queued outbound audio must be flushed."""

    reason: str = "barge_in"


@dataclass(frozen=True, slots=True)
class Transcript:
    """Text transcript emitted by a provider (user or assistant speech)."""

    role: str
    text: str
    is_final: bool = True


@dataclass(frozen=True, slots=True)
class ToolCall:
    """Tool invocation requested by an AI provider."""

    call_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


ProviderEvent = AudioChunk | Interrupt | Transcript | ToolCall


@runtime_checkable
class VoiceProvider(Protocol):
    """Pluggable async voice provider interface."""

    async def connect(self, session_config: SessionConfig) -> None: ...

    async def send_audio(self, pcm16_bytes: bytes, sample_rate: int) -> None: ...

    def receive_events(self) -> AsyncIterator[ProviderEvent]: ...

    async def close(self) -> None: ...

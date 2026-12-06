# Architecture

## 1. Design Goals

- **Zero native telecom bloat in Python**: Pure-Python `asyncio` for SIP signaling and RTP media (no PJSIP/C-extension build headaches in the app container).
- **Real PBX in front**: Asterisk handles SIP trunking, NAT traversal, endpoint registration, dialplans, and call transfers.
- **Provider-agnostic Voice AI**: A single async `VoiceProvider` contract supports echo/test mode, Gemini Live, OpenAI Realtime, and fully offline local STT → LLM → TTS pipelines.
- **Low-latency full-duplex audio**: 20 ms RTP pacing, streaming audio in/out, and clean barge-in (interruption) support.

---

## 2. System Overview

```mermaid
flowchart LR
    SP["SIP Softphone / PSTN Trunk"] <-->|"SIP (5060) + RTP"| AST["Asterisk PBX (Docker, PJSIP)"]
    AST <-->|"SIP INVITE/BYE + RTP (PCMU 8kHz)"| BRIDGE["sip-to-ai (Python asyncio)"]

    subgraph BRIDGE["sip-to-ai (Python asyncio)"]
        SIP["sip/ Signaling & SDP"]
        RTP["rtp/ UDP Media & Codec"]
        FEAT["features/ Call Apps"]
        AI["ai/ VoiceProvider"]
        SIP <--> RTP
        RTP <--> FEAT
        FEAT <--> AI
    end

    AI <-->|"WebSocket / gRPC"| CLOUD["Gemini Live / OpenAI Realtime"]
    AI <-->|"Local IPC / HTTP"| LOCAL["Offline Pipeline (Whisper + Ollama + Piper)"]
```

---

## 3. Components & Boundaries

### 3.1 Asterisk PBX (`asterisk/`)
- **Role**: Front-door PBX running in Docker (`pjsip.conf`, `extensions.conf`, `rtp.conf`).
- **Responsibilities**:
  - Registers local softphone extensions (e.g., `1001`, `1002`) for Phase 1 demos.
  - Routes designated AI extensions (e.g., `2000` echo/demo, `2001` AI assistant, `2002` spam screener) to the `sip-to-ai` bridge via SIP trunk/endpoint.
  - Handles call transfers (REFER / dialplan bridge) when Phase 3 features hand a screened caller to a human extension.

### 3.2 SIP Signaling (`src/sip_to_ai/sip/`)
- **Role**: Pure-Python `asyncio` UDP/TCP SIP User Agent Server (UAS).
- **Responsibilities**:
  - Parses and generates SIP messages (`INVITE`, `100 Trying`, `180 Ringing`, `200 OK`, `ACK`, `BYE`, `CANCEL`, `OPTIONS`).
  - Negotiates SDP: prefers `PCMU` (G.711 μ-law, payload type 0, 8000 Hz, 20 ms ptime), optional `PCMA` (PT 8) and `telephone-event` (DTMF, PT 101).
  - Manages call session lifecycle and allocates/releases per-call RTP UDP ports from a configured pool (e.g., `10000-10100`).

### 3.3 RTP Media & Codecs (`src/sip_to_ai/rtp/`)
- **Role**: Full-duplex UDP RTP packet reader/writer and audio frame adapter.
- **Responsibilities**:
  - Parses/builds 12-byte RTP headers (sequence numbers, timestamps, SSRC, marker bit).
  - Converts G.711 μ-law (8 kHz, 160 bytes / 20 ms) ↔ signed 16-bit linear PCM (`pcm16`).
  - Resamples between 8 kHz telephony audio and AI provider native rates (16 kHz / 24 kHz).
  - Enforces 20 ms outbound frame pacing and drops queued outbound frames immediately on barge-in.

### 3.4 Pluggable Voice AI (`src/sip_to_ai/ai/`)
- **Role**: Async provider abstraction isolating telephony from model APIs.
- **Core Protocol (`VoiceProvider`)**:
  - `connect(session_config) -> None`
  - `send_audio(pcm16_bytes: bytes, sample_rate: int) -> None`
  - `receive_events() -> AsyncIterator[AudioChunk | Interrupt | Transcript | ToolCall]`
  - `close() -> None`
- **Adapters**:
  - **Phase 1 (`EchoProvider` / `ToneProvider`)**: Loops caller audio back (or plays a test tone) so the SIP/RTP stack can be verified with zero API keys.
  - **Phase 2 (`GeminiLiveProvider`, `OpenAIRealtimeProvider`)**: Bidirectional WebSocket streaming with native voice activity detection (VAD) and server-side/client-side barge-in.
  - **Phase 2 (`LocalOfflineProvider`)**: Optional fully local pipeline (Silero/WebRTC VAD → `faster-whisper` STT → local LLM via OpenAI-compatible/Ollama endpoint → Piper/Kokoro TTS).

### 3.5 Call Features (`src/sip_to_ai/features/`)
- **Role**: Stateful call applications built on top of `CallSession` + `VoiceProvider` (Phase 3).
- **Planned Apps**:
  - **AI Spam Screener**: Greets unknown callers, asks name and purpose, classifies spam vs. legitimate via tool call, hangs up on spam or triggers Asterisk transfer/bridge for legitimate callers.
  - **AI Receptionist**: Answers when unavailable, collects caller details and reason for calling, logs a structured summary/transcript.

---

## 4. Audio & Network Contracts

| Parameter | Default | Notes |
| --- | --- | --- |
| SIP Transport | UDP (port `5060` Asterisk, `5070` bridge) | Avoids port conflict on host networking |
| Telephony Codec | `PCMU` (G.711 μ-law, PT 0) | Universal Asterisk & softphone support |
| Packetization (`ptime`) | `20 ms` (160 samples @ 8 kHz) | Strict pacing for smooth playback |
| Internal PCM Format | Signed 16-bit little-endian (`pcm16`), mono | Converted at provider boundary if needed |
| Bridge RTP Port Range | `10000-10100/udp` | Exposed in Docker Compose |

---

## 5. Testing & QA Strategy

- **Unit tests (`tests/`)**: SIP parser/serializer, SDP negotiation, RTP header/codec math, resampling, and `VoiceProvider` mock tests.
- **Integration tests**: Dockerized Asterisk + `sip-to-ai` in `EchoProvider` mode driven by SIPp (or Python UAC) verifying `INVITE → 200 OK → RTP loopback → BYE` cleanly in CI.
- **Manual demo**: Register a local softphone (Linphone / MicroSIP / Zoiper) to Asterisk extension `1001` and dial `2000` (echo) or `2001` (AI).

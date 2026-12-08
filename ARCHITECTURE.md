# Architecture

## 1. Design Goals

- **Zero native telecom bloat in Python**: Pure-Python `asyncio` for SIP signaling, RTP media, ITU-T G.711 mu-law codecs (no `audioop` or C extensions), and WebSocket audio rooms.
- **Dual front door, one Voice AI engine**: Callers can connect either from real SIP softphones / PSTN trunks via **Asterisk PBX** or directly from any laptop/mobile browser via the **Interactive Web QR Dialer** (zero app install).
- **Multiplayer live voice rooms**: Up to 6 callers can scan a live room QR code and share one Gemini Live conversation using a pure-Python 20 ms **mix-minus** audio mixer (so nobody hears their own echo and each room uses only one AI session).
- **Provider-agnostic Voice AI**: A single async `VoiceProvider` protocol supports **Gemini Live** (primary), zero-key **Echo** / **Tone** diagnostic modes, and future cloud or local offline adapters.
- **Voice-first UX & cost guardrails**: AI voice transcripts remain strictly in server background logs (never cluttered on screen), while `WEB_ACCESS_TOKEN`, concurrency limits, and call-duration timers protect public deployments.

---

## 2. High-Level System Topology

```mermaid
flowchart LR
    subgraph CALLERS["Callers"]
        SP["SIP Softphone / PSTN Trunk\n(Baresip, Linphone, Zoiper)"]
        WEB["Laptop & Phone Browsers\n(Direct URL or Live Room QR)"]
    end

    subgraph EDGE["Ingress & PBX (Docker / GCP Compute Engine)"]
        AST["Asterisk PBX (PJSIP)\nUDP 5060 + RTP 10200-10300\nDynamic ASTERISK_EXTERNAL_IP"]
        CADDY["Caddy Reverse Proxy (GCP)\nTCP 80/443 Auto Let's Encrypt\n(<VM_IP>.sslip.io)"]
    end

    subgraph BRIDGE["sip-to-ai (Pure-Python asyncio)"]
        SIP["sip/ UAS & SDP\nUDP 5070"]
        RTP["rtp/ UDP Media & Codecs\nUDP 10000-10100 (20 ms pacing)"]
        WEB_SRV["web/ Single-Port HTTP + WS\nTCP 8080 (/, /qr, /ws/call)"]
        MIX["web/ 20 ms Mix-Minus\nConference Room Mixer"]
        HOT["features/hotlines.py\n3-Persona Registry (2001-2003)"]
        AI["ai/ VoiceProvider\n(GeminiLive / Echo / Tone)"]

        SIP <--> RTP
        RTP <--> HOT
        WEB_SRV <--> MIX
        MIX <--> HOT
        HOT <--> AI
    end

    SP <-->|"SIP + RTP (PCMU 8 kHz)"| AST
    AST <-->|"SIP INVITE/BYE + RTP"| SIP
    WEB <-->|"HTTPS + WSS (PCM16 16/24 kHz)"| CADDY
    CADDY <-->|"HTTP + WS (8080)"| WEB_SRV
    AI <-->|"BidiGenerateContent WSS"| GEMINI["Google Gemini Live API\n(16 kHz in / 24 kHz out)"]
```

---

## 3. Live Group Call Audio Pipeline (20 ms Mix-Minus)

When a caller starts a Web call, `sip-to-ai` opens a live room (`room=<id>`) and updates the inline **Add Friends to Join This Call** QR code on screen. Friends who scan that QR code join the exact same room:

```mermaid
flowchart LR
    P1["Caller 1 (Laptop)"] -->|"16 kHz PCM16 in"| MIX["20 ms Mix-Minus Mixer"]
    P2["Caller 2 (Phone QR)"] -->|"16 kHz PCM16 in"| MIX
    P3["Caller 3 (Phone QR)"] -->|"16 kHz PCM16 in"| MIX

    MIX -->|"Sum(P1+P2+P3) @ 16 kHz"| AI["1 Shared Gemini Live Session"]
    AI -->|"24 kHz PCM16 + Interrupt"| MIX

    MIX -->|"AI + (P2+P3) [no self-echo]"| P1
    MIX -->|"AI + (P1+P3) [no self-echo]"| P2
    MIX -->|"AI + (P1+P2) [no self-echo]"| P3
```

- **Mix-minus math**: Every 20 ms tick, each participant receives the sum of the AI's audio plus all *other* human participants' audio (subtracting their own mic signal), clamped to signed 16-bit PCM (`[-32768, 32767]`).
- **Single AI session per room**: Up to 6 participants share one `VoiceProvider` instance; when the last participant disconnects (or `WEB_MAX_CALL_SECONDS` expires), the room closes its AI session automatically.
- **Barge-in flush**: When Gemini Live emits `serverContent.interrupted: true`, `sip-to-ai` immediately flushes queued outbound AI audio frames (both in RTP transport and WebSocket room playback).

---

## 4. Components & Module Boundaries

### 4.1 Asterisk PBX (`asterisk/`)
- **Files**: `Dockerfile` (`alpine:3.21`), `entrypoint.sh`, `config/pjsip.conf`, `config/extensions.conf`, `config/rtp.conf`, `config/modules.conf`, `config/logger.conf`.
- **Dynamic NAT / External IP**: `entrypoint.sh` injects `ASTERISK_EXTERNAL_IP` into `external_media_address` and `external_signaling_address` at container boot (defaults to local Wi-Fi IP `10.0.0.155`; set to the Compute Engine VM's external IP in GCP).
- **Endpoints & Dialplan**:
  - Softphone accounts `1001` (`1001pass`) and `1002` (`1002pass`) with `direct_media=no`, `rtp_symmetric=yes`, `force_rport=yes`, `rewrite_contact=yes`.
  - Trunk `sip-to-ai` targeting `sip:sip-to-ai:5070` over the internal Docker bridge network `sipnet`.
  - Routes extensions `2001`-`2003` (and utility `2000`, `2009`) to `PJSIP/<ext>@sip-to-ai`.

### 4.2 Pure-Python SIP Signaling (`src/sip_to_ai/sip/`)
- **Files**: `message.py`, `sdp.py`, `server.py`.
- **Responsibilities**:
  - Async UDP SIP User Agent Server (UAS) handling `INVITE`, `100 Trying`, `180 Ringing`, `200 OK`, `ACK`, `BYE`, `CANCEL`, `OPTIONS`, including compact SIP headers.
  - SDP negotiation preferring `PCMU` (G.711 mu-law, PT 0, 8000 Hz, `ptime:20`).
  - Extracts dialed extension from Request-URI (`sip:2001@...` -> `2001`).
  - Bounded RTP port pool (`RTP_PORT_MIN`-`RTP_PORT_MAX`, default `10000-10100`) with guaranteed release on `BYE`, `CANCEL`, or session errors.

### 4.3 RTP Media & Pure-Python Codecs (`src/sip_to_ai/rtp/`)
- **Files**: `codec.py`, `packet.py`, `transport.py`.
- **Responsibilities**:
  - ITU-T G.711 mu-law <-> signed 16-bit PCM (`pcm16`) lookup tables written in pure Python (Python 3.12/3.13+ compatible, zero `audioop` dependency).
  - Clean linear-interpolating PCM16 resampler between `8 kHz` telephony audio and `16 kHz` / `24 kHz` AI audio.
  - 12-byte RTP header parser/builder and full-duplex UDP transport with strict 20 ms monotonic outbound pacing (160 bytes PCMU per packet) and immediate `flush_outbound()` on barge-in.

### 4.4 Pluggable Voice AI (`src/sip_to_ai/ai/`)
- **Files**: `base.py`, `gemini_live.py`, `echo.py`, `tone.py`.
- **Core Protocol (`VoiceProvider`)**:
  - `connect(session_config) -> None`
  - `send_audio(pcm16_bytes: bytes, sample_rate: int) -> None`
  - `receive_events() -> AsyncIterator[AudioChunk | Interrupt | Transcript | ToolCall]`
  - `close() -> None`
- **Adapters**:
  - **`GeminiLiveProvider`**: Connects over `websockets` to Gemini Multimodal Live (`wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent`), completes the `setup` / `setupComplete` handshake with `responseModalities: ["AUDIO"]`, persona `systemInstruction`, and `prebuiltVoiceConfig.voiceName`, streams 16 kHz PCM16 via `realtimeInput.mediaChunks`, decodes 24 kHz PCM16 output into `AudioChunk`, and emits `Interrupt` on `serverContent.interrupted`.
  - **`EchoProvider` / `ToneProvider`**: Zero-API-key diagnostic adapters for loopback verification (`2000`) and 440 Hz speaker check (`2009`).

### 4.5 Shared Hotline Directory (`src/sip_to_ai/features/hotlines.py`)
Single source of truth used by both `session.py` (SIP) and `web/server.py` (Browser):

| Extension | Persona | Provider | Voice | Visibility |
| --- | --- | --- | --- | --- |
| `2001` | **Trivia** | `gemini` | `Puck` | Public (Web UI, `/qr`, SIP) |
| `2002` | **Brutally Roast You** | `gemini` | `Charon` | Public (Web UI, `/qr`, SIP) |
| `2003` | **Lover** | `gemini` | `Aoede` | Public (Web UI, `/qr`, SIP) |
| `2000` | **Echo Test** | `echo` | — | Hidden utility (manual dial / tests) |
| `2009` | **440 Hz Test Tone** | `tone` | — | Hidden utility (manual dial / tests) |

### 4.6 Single-Port Web QR Dialer (`src/sip_to_ai/web/`)
- **Files**: `server.py`, `ui.py`.
- **Architecture**: Built directly on `websockets`' native HTTP `process_request` + WebSocket upgrade handler on a single port (`WEB_PORT` / `PORT`, default `8080`) with zero heavy web framework overhead.
- **HTTP & WebSocket Endpoints**:

| Endpoint | Type | Purpose |
| --- | --- | --- |
| `GET /` | HTTP | Retro-modern voice-only Web Dialer UI (3 persona cards, Web Audio dual-tone DTMF keypad, live waveform, call timer, embedded `DEFAULT_TOKEN` for direct laptop calls, live **Add Friends to Join This Call** QR card, metadata-only recap). |
| `GET /qr` | HTTP | Printable/full-screen QR code page generated offline with `segno` (`omitsize=True`, `viewBox`, `border=4`, `crispEdges`), supporting `?room=<id>&ext=<ext>`. |
| `GET /api/hotlines` | HTTP | JSON array of the 3 public personas. |
| `GET /health` | HTTP | JSON health check (`status`, `active_web_calls`, `max_web_calls`). |
| `WS /ws/call` | WebSocket | Accepts `?ext=2001&room=<id>&token=<secret>`; validates token (`4401`), enforces room/call limits (`4429`) and max duration, streams binary PCM16 audio frames, and sends JSON control frames (`audio_format`, `room`, `participants`, `interrupt`, `status`, `error`, `summary`). |

- **Privacy & Background Transcripts**: AI `Transcript` events are logged strictly on the server logger (`logger.info`) and are never forwarded to the browser or rendered on screen.

---

## 5. Audio, Network & Port Contracts

| Component | Protocol / Port | Purpose |
| --- | --- | --- |
| Caddy (GCP only) | `80/tcp`, `443/tcp` | Automatic Let's Encrypt HTTPS + WebSocket reverse proxy (`<VM_IP>.sslip.io` -> `sip-to-ai:8080`) |
| `sip-to-ai` Web QR Dialer | `8080/tcp` | HTTP UI, `/qr`, `/health`, `/api/hotlines`, and `/ws/call` |
| Asterisk SIP | `5060/udp` | Softphone registration (`1001`/`1002`) and call signaling |
| Asterisk RTP | `10200-10300/udp` | Softphone media (kept disjoint from bridge RTP pool) |
| `sip-to-ai` SIP | `5070/udp` | Internal SIP UAS receiving calls from Asterisk |
| `sip-to-ai` RTP | `10000-10100/udp` | Bridge media pool (20 ms `PCMU` 8 kHz) |

| Audio Stage | Format | Sample Rate | Framing |
| --- | --- | --- | --- |
| Telephony (Asterisk <-> Bridge) | G.711 mu-law (`PCMU`, PT 0) | 8,000 Hz | 20 ms (160 bytes) |
| Web Browser <-> Bridge (WS) | Signed 16-bit LE PCM (`pcm16`), mono | 16 kHz in / 24 kHz out | Binary WS frames |
| Bridge <-> Gemini Live (WSS) | Base64 `audio/pcm` (`pcm16`), mono | 16 kHz in / 24 kHz out | Streaming JSON |

---

## 6. Deployment Topologies

1. **Local Docker (`docker-compose.yml`)**: Runs `asterisk` + `sip-to-ai` on the `sipnet` bridge network for local Wi-Fi Baresip/Linphone calls and `http://localhost:8080` (optionally paired with `cloudflared tunnel --url http://localhost:8080` for mobile HTTPS).
2. **GCP Compute Engine (`docker-compose.yml` + `docker-compose.gcp.yml`)**: Adds `caddy:2-alpine` with `deploy/gcp/Caddyfile` for automatic Let's Encrypt TLS on `https://<VM_EXTERNAL_IP>.sslip.io` (zero domain purchase needed), paired with VPC ingress rules `allow-sip-to-ai-web` (`tcp:80,443`) and `allow-sip-to-ai-voip` (`udp:5060,10200-10300`). See [deploy/gcp/README.md](./deploy/gcp/README.md).

---

## 7. Security & Cost Guardrails

- **Secrets hygiene**: `.env` is gitignored; API keys are stored in `~/.config` / VM `.env` (`chmod 600`) and never committed.
- **Access control**: `WEB_ACCESS_TOKEN` protects `/ws/call` (`4401` on mismatch) and is automatically embedded in `/qr` invite links and `/` direct laptop sessions.
- **Quota protection**: `WEB_MAX_CONCURRENT_CALLS` (default `2`, returns `4429` when full) and `WEB_MAX_CALL_SECONDS` (default `300` s auto-hangup) bound simultaneous Gemini Live usage.

---

## 8. Testing & Verification Strategy

| Test Suite | Coverage |
| --- | --- |
| `tests/test_sip.py` | SIP parse/serialize, compact headers, SDP PCMU negotiation, RTP port pool lifecycle, `OPTIONS`/`INVITE`/`ACK`/`BYE`/`CANCEL` |
| `tests/test_rtp.py` | Pure-Python G.711 mu-law roundtrip, 8/16/24 kHz resampling, RTP packet framing, 20 ms pacing & barge-in flush |
| `tests/test_gemini_live.py` | Config env routing, Echo/Tone providers, missing-key error handling, mocked Gemini Live WS handshake/streaming/barge-in |
| `tests/test_hotlines.py` | 3-persona public directory, SIP persona/voice routing, `WEB_*` & `PORT` config fallback |
| `tests/test_web_dialer.py` | `/`, `/qr` SVG `viewBox` & `crispEdges`, `/api/hotlines`, `/health`, `4401` token check, `4429` concurrency cap, background-only transcripts, live WS echo & multi-person mix-minus group rooms |
| `tests/test_e2e_call.py` | Live asyncio SIP UAC + RTP loopback RTT test (`INVITE -> 200 OK -> ACK -> 10 RTP packets -> BYE`), auto-skips cleanly offline |

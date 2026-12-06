# Roadmap

## Team Ownership

- **Tech Lead**: Architecture, interfaces, milestone tracking, code reviews, Git hygiene.
- **Telecom & Asterisk Engineer**: Dockerized Asterisk (`asterisk/`), PJSIP endpoints/trunks, dialplan routing, call transfer mechanics, softphone setup guide.
- **Voice AI & Python Engineer**: `src/sip_to_ai/` (`sip/`, `rtp/`, `ai/`, `features/`), `VoiceProvider` adapters, audio resampling, barge-in handling.
- **SIP QA & DevOps Engineer**: `docker-compose.yml`, CI pipeline, automated SIP/RTP test harness (pytest + SIPp), latency/audio quality checks.

---

## Phase 1: Local Docker Asterisk + Pure-Python `asyncio` SIP/RTP Bridge + Softphone Demo

**Goal**: Make a real voice call from a local softphone through Dockerized Asterisk to our pure-Python `asyncio` bridge and hear clean two-way audio with zero external AI API dependencies.

### Deliverables
1. **Dockerized Asterisk (`asterisk/`)**
   - `Dockerfile` + minimal PJSIP config (`pjsip.conf`, `extensions.conf`, `rtp.conf`).
   - Preconfigured softphone extension (`1001`) and SIP trunk to `sip-to-ai` (`2000` echo/demo).
2. **Pure-Python `asyncio` SIP/RTP Bridge (`src/sip_to_ai/`)**
   - SIP UAS handling `INVITE`, `100 Trying`, `200 OK`, `ACK`, `BYE`, `CANCEL`, `OPTIONS`.
   - SDP parser/builder for `PCMU` (8 kHz, 20 ms).
   - Async UDP RTP receiver/sender with G.711 μ-law ↔ PCM16 conversion and 20 ms pacing.
   - `EchoProvider` (loopback) + `ToneProvider` (440 Hz test tone) implementing the `VoiceProvider` interface.
3. **DevOps, QA & Softphone Demo**
   - `docker-compose.yml` bringing up `asterisk` + `sip-to-ai` with one command.
   - Unit tests for SIP/SDP/RTP + automated call-setup smoke test.
   - Step-by-step softphone demo instructions in `README.md`.

### Exit Criteria
- `docker compose up` starts cleanly on Linux/macOS.
- Softphone registers to `1001`, dials `2000`, hears clear audio echo, and hangs up cleanly with zero leaked sockets/ports.
- Automated test suite passes in CI.

---

## Phase 2: Pluggable Realtime AI & Optional Local Offline Mode

**Goal**: Swap `EchoProvider` for live conversational AI via config/env, with smooth barge-in and an optional 100% local offline stack.

### Deliverables
1. **Realtime Cloud Adapters (`src/sip_to_ai/ai/`)**
   - `GeminiLiveProvider` (Gemini Multimodal Live WebSocket API).
   - `OpenAIRealtimeProvider` (OpenAI Realtime WebSocket API).
   - Resampling pipeline (8 kHz ↔ 16 kHz / 24 kHz) and barge-in queue flush when caller interrupts.
2. **Optional Local Offline Mode**
   - `LocalOfflineProvider`: VAD → STT (`faster-whisper`) → LLM (Ollama / OpenAI-compatible local server) → TTS (Piper / Kokoro).
   - Optional Docker Compose profile (`--profile offline`) so cloud-only users stay lightweight.
3. **QA & Observability**
   - Provider contract tests with mocked WebSockets.
   - Per-call latency metrics (first-byte audio response time, RTP packet loss/jitter counters).

### Exit Criteria
- Selecting `AI_PROVIDER=gemini | openai | offline | echo` works without code changes.
- Natural turn-taking and barge-in verified on a live softphone call.

---

## Phase 3: Fun Call Features (AI Spam Screener & Receptionist)

**Goal**: Showcase practical, fun telephony-AI applications built cleanly on top of the Phase 2 engine.

### Deliverables
1. **AI Spam Screener (`src/sip_to_ai/features/spam_screener.py`)**
   - Answers unknown callers, asks who is calling and why.
   - Uses structured tool calls to classify `allow` vs. `spam` vs. `voicemail`.
   - Hands allowed callers off to a human extension via Asterisk transfer/bridge; politely disconnects spam.
2. **AI Receptionist (`src/sip_to_ai/features/receptionist.py`)**
   - Configurable persona/greeting and business hours.
   - Collects caller name, callback number, and message; writes structured JSON/Markdown call summaries.
3. **Call Logs & Demo Scenarios**
   - Sample dialplan extensions (`2001` assistant, `2002` spam screener, `2003` receptionist).
   - End-to-end QA scripts simulating spam vs. legitimate calls.

### Exit Criteria
- Dialing `2002` screens a caller and either transfers to `1001` or hangs up based on conversation outcome.
- Dialing `2003` takes a message and saves a clean call summary.

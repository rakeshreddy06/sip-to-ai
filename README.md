# sip-to-ai

Open-source, pure-Python `asyncio` SIP/RTP bridge connecting Asterisk (PJSIP) to pluggable real-time Voice AI models (Gemini Live, OpenAI Realtime, and optional local offline STT/LLM/TTS).

## Project Status

Repository skeleton initialized. See:
- [ARCHITECTURE.md](./ARCHITECTURE.md) — system design, audio/signaling contracts, and module boundaries
- [ROADMAP.md](./ROADMAP.md) — phased milestones and team ownership

## Repository Layout

```text
sip-to-ai/
├── asterisk/          # Dockerized Asterisk (PJSIP) config and dialplan
├── src/sip_to_ai/
│   ├── sip/           # Pure-Python asyncio SIP signaling & SDP negotiation
│   ├── rtp/           # UDP RTP media transport, framing, and G.711/PCM codecs
│   ├── ai/            # Pluggable VoiceProvider interface & AI adapters
│   └── features/      # Call apps (Phase 3: AI spam screener, receptionist)
├── tests/             # Unit, protocol, and SIPp/Docker integration tests
├── ARCHITECTURE.md
├── ROADMAP.md
└── pyproject.toml
```

## Quick Start (Target Workflow)

1. Copy `.env.example` to `.env` and fill in provider credentials (not needed for Phase 1 loopback/echo mode).
2. Start Asterisk and the SIP-to-AI bridge with Docker Compose (added in Phase 1).
3. Register a local SIP softphone (e.g. Linphone, Zoiper, MicroSIP) against Asterisk and dial the AI extension.

## License

MIT (to be finalized with `LICENSE` file in Phase 1).

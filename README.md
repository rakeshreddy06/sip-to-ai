# sip-to-ai

Open-source, pure-Python `asyncio` SIP/RTP bridge connecting Asterisk (PJSIP) to pluggable real-time Voice AI models, with **Gemini Live** as the primary backend and built-in zero-key Echo/Tone test extensions.

## Architecture & Docs

- [ARCHITECTURE.md](./ARCHITECTURE.md) — system design, audio/signaling contracts, and module boundaries
- [ROADMAP.md](./ROADMAP.md) — phased milestones and team ownership
- [asterisk/README.md](./asterisk/README.md) — Asterisk PJSIP details and softphone tips
- [deploy/gcp/README.md](./deploy/gcp/README.md) — GCP Compute Engine + automatic HTTPS (Caddy) deployment guide

## Repository Layout

```text
sip-to-ai/
├── asterisk/              # Dockerized Asterisk (PJSIP) config and dialplan
├── src/sip_to_ai/
│   ├── sip/               # Pure-Python asyncio SIP signaling & SDP negotiation
│   ├── rtp/               # UDP RTP media transport, framing, and G.711/PCM codecs
│   ├── ai/                # Pluggable VoiceProvider interface & Gemini Live / Echo / Tone adapters
│   ├── web/               # Interactive Web QR Dialer (HTTP + WebSocket on port 8080)
│   └── features/          # Shared Hotline Directory (2001-2003 personas + 2000/2009 utility)
├── deploy/gcp/            # Caddyfile & GCP Compute Engine deployment guide
├── tests/                 # Unit tests and asyncio SIP/RTP e2e smoke test
├── Dockerfile             # sip-to-ai bridge container (Python 3.11-slim)
├── docker-compose.yml     # Asterisk + sip-to-ai local stack
├── docker-compose.gcp.yml # GCP Compute Engine + Caddy automatic HTTPS override
├── .env.example           # Environment variable template
├── ARCHITECTURE.md
├── ROADMAP.md
├── LICENSE
└── pyproject.toml
```

## Quick Start

### 1. Configure environment

```bash
cp .env.example .env
```

Open `.env` and add your `GEMINI_API_KEY` (required for extension `2001`). You can leave it empty if you only want to run the zero-key Echo test on extension `2000`.

### 2. Start Asterisk and the SIP-to-AI bridge

```bash
docker compose up --build
```

This starts:
- `asterisk` on UDP `5060` (SIP) and `10200-10300` (RTP)
- `sip-to-ai` on UDP `5070` (SIP), UDP `10000-10100` (RTP), and TCP `8080` (Web QR Dialer)

### 3. Register a softphone and make a call

Configure any free SIP softphone (Baresip, Linphone, Zoiper, or MicroSIP) with:

| Setting | Value |
| --- | --- |
| SIP Server / Host | `localhost:5060` (UDP) |
| Username / Extension | `1001` |
| Password | `1001pass` |

Once registered, dial any extension from the Hotline Directory below.

## Hotline Directory

Both SIP softphones (via Asterisk) and the Web QR Dialer share the same 3-persona lineup:

| Extension | Persona | Provider | Notes |
| --- | --- | --- | --- |
| `2001` | **Trivia** | Gemini Live | Energetic live voice trivia game-show host |
| `2002` | **Brutally Roast You** | Gemini Live | Sharp comedy-club roast comic |
| `2003` | **Lover** | Gemini Live | Warm, playful late-night romantic companion |

*(Diagnostic utility extensions **`2000`** Echo Test and **`2009`** 440 Hz Test Tone remain available over SIP/WebSocket with zero API keys.)*

## QR Code, Web Dialer & Live Group Calls

Call any persona straight from a desktop or mobile browser without installing a SIP app, and invite friends into the exact same live AI call:

- **Web Dialer:** Open `http://localhost:8080` for the 3-persona picker, touch-tone keypad, live voice waveform, and an inline **Add Friends to Join This Call** QR card (AI voice text stays hidden in the background).
- **Live Group Call Rooms:** Starting a call opens a live multi-person room (up to 6 participants sharing one Gemini Live session via a pure-Python 20 ms mix-minus audio mixer so nobody hears their own echo) and updates the QR code on screen to join that exact call.
- **Full-Screen / Printable QR Code:** Open `http://localhost:8080/qr` to display or print a scalable SVG QR code that opens the dialer on any smartphone.
- **Instant mobile HTTPS tunnel (local):** Mobile browsers require HTTPS for microphone access. Expose port `8080` in one line with Cloudflare Tunnel:

```bash
cloudflared tunnel --url http://localhost:8080
```

- **Permanent public hosting on GCP Compute Engine:** Run Asterisk + the Web QR Dialer with automatic Let's Encrypt HTTPS (`sslip.io` or your own domain) using `docker-compose.gcp.yml` — see [deploy/gcp/README.md](./deploy/gcp/README.md).
- **Key environment variables for public deployments:**
  - `ASTERISK_EXTERNAL_IP` — public IP advertised by Asterisk for SIP/RTP (defaults to `10.0.0.155` for local Wi-Fi)
  - `PUBLIC_DOMAIN` — domain served by Caddy with automatic HTTPS (e.g. `<VM_EXTERNAL_IP>.sslip.io`)
  - `WEB_ACCESS_TOKEN` — requires a secret token in the URL/WebSocket (automatically appended to `/qr` links)
  - `WEB_MAX_CONCURRENT_CALLS` — caps simultaneous browser calls (default `2`)
  - `WEB_MAX_CALL_SECONDS` — auto-hangs up calls after a time limit (default `300` seconds)
  - `WEB_PUBLIC_URL` — optional override for the public HTTPS URL encoded into `/qr`

## Running Tests

Install dev dependencies in a virtual environment and run `pytest`:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,realtime]"
pytest
```

The end-to-end SIP/RTP smoke test in `tests/test_e2e_call.py` skips cleanly when no live bridge is reachable so `pytest` stays green offline. To run it against a live `sip-to-ai` bridge (for example while `docker compose up` is running):

```bash
SIP_TEST_HOST=127.0.0.1 SIP_TEST_PORT=5070 pytest tests/test_e2e_call.py -v -s
```

## License

MIT — see [LICENSE](./LICENSE).

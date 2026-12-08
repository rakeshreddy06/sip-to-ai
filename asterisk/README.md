# Asterisk PBX Configuration (`asterisk/`)

Minimal Dockerized Asterisk (PJSIP) front-door PBX for `sip-to-ai`.

## Files

- [`Dockerfile`](./Dockerfile) — Alpine-based Asterisk image with PJSIP enabled, running in the foreground (`asterisk -f -vvv`) via `entrypoint.sh`.
- [`entrypoint.sh`](./entrypoint.sh) — POSIX shell entrypoint that injects `ASTERISK_EXTERNAL_IP` (default `10.0.0.155`) into `pjsip.conf` before starting Asterisk.
- [`config/pjsip.conf`](./config/pjsip.conf) — UDP transport (`0.0.0.0:5060`), local softphone accounts (`1001`, `1002`), and the `sip-to-ai` bridge trunk (`sip:sip-to-ai:5070`).
- [`config/extensions.conf`](./config/extensions.conf) — Dialplan routing local and AI extensions.
- [`config/rtp.conf`](./config/rtp.conf) — Bounded RTP port range (`10200-10300/udp`), kept separate from the Python bridge (`10000-10100/udp`).
- [`config/modules.conf`](./config/modules.conf) — Autoloads PJSIP/RTP/codec modules while disabling legacy `chan_sip` and unused subsystems.
- [`config/logger.conf`](./config/logger.conf) — Clean console logging for Docker stdout.

## Fun Hotline Directory & Local Extensions

Local softphones (`1001`, `1002`) and the Web QR Dialer share the same extension map:

| Extension | Target | Hotline / Purpose |
| --- | --- | --- |
| `1001` | Local softphone `1001` | Primary softphone (`1001` / `1001pass`) |
| `1002` | Local softphone `1002` | Secondary softphone (`1002` / `1002pass`) |
| `2000` | `PJSIP/2000@sip-to-ai` | Echo Test (no API key required) |
| `2001` | `PJSIP/2001@sip-to-ai` | Trivia (Gemini Live) |
| `2002` | `PJSIP/2002@sip-to-ai` | Brutally Roast You (Gemini Live) |
| `2003` | `PJSIP/2003@sip-to-ai` | Lover (Gemini Live) |
| `2009` | `PJSIP/2009@sip-to-ai` | 440 Hz Test Tone |

## Dynamic External IP (`ASTERISK_EXTERNAL_IP`)

`entrypoint.sh` updates `external_media_address` and `external_signaling_address` in `/etc/asterisk/pjsip.conf` on every container start while keeping `local_net=172.16.0.0/12` for internal Docker traffic to `sip-to-ai`:

- **Local Wi-Fi (default):** Leave `ASTERISK_EXTERNAL_IP` unset (defaults to `10.0.0.155`).
- **GCP Compute Engine:** Set `ASTERISK_EXTERNAL_IP=<VM_EXTERNAL_IP>` in `.env` or `docker-compose.yml` so remote SIP clients get two-way audio over the VM's public IP.

## Softphone Setup (Baresip, Linphone, Zoiper, or MicroSIP)

1. Open your softphone and add a new **SIP Account**:
   - **SIP Server / Domain / Host:** `localhost:5060` (your LAN IP on Wi-Fi, or your GCP VM external IP)
   - **Transport:** `UDP`
   - **Username / Extension:** `1001` (or `1002` for a second phone)
   - **Password:** `1001pass` (or `1002pass` for `1002`)
   - **Audio Codec:** enable `PCMU` (`G.711 u-law` / `ulaw`) — `PCMA` (`alaw`) is also accepted on the softphone leg
2. Wait for the softphone status to show **Registered**.
3. Dial any hotline extension:
   - **`2000`** for the zero-key **Echo Test** (verifies SIP + RTP audio round-trip).
   - **`2001`** (Trivia), **`2002`** (Brutally Roast You), or **`2003`** (Lover) for the **Gemini Live** personas.
   - **`2009`** for a **440 Hz Test Tone**.

## Build & Quick Verification

Build the standalone Asterisk image:

```bash
docker build -t sip-to-ai-asterisk ./asterisk
```

Once running (via Docker Compose or standalone), inspect PJSIP and the dialplan inside the container:

```bash
docker exec -it <asterisk-container> asterisk -rx "pjsip show endpoints"
docker exec -it <asterisk-container> asterisk -rx "dialplan show from-internal"
```

To trace live SIP messages during troubleshooting:

```bash
docker exec -it <asterisk-container> asterisk -rx "pjsip set logger on"
```

# Asterisk PBX Configuration (Phase 1)

Owner: **Telecom & Asterisk Engineer**

Planned files:
- `Dockerfile` — minimal Asterisk image with PJSIP enabled
- `config/pjsip.conf` — softphone extension (`1001`) and `sip-to-ai` bridge endpoint
- `config/extensions.conf` — dialplan routing (`2000` echo/demo, `2001` AI assistant, `2002` spam screener, `2003` receptionist)
- `config/rtp.conf` — bounded RTP port range matching Docker Compose

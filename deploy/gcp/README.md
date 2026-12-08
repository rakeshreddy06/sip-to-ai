# Deploying `sip-to-ai` on GCP Compute Engine (HTTPS Web QR Dialer + Asterisk SIP)

This guide deploys the full `sip-to-ai` stack — **Asterisk PJSIP**, the **Python SIP/RTP + Web QR Dialer bridge**, and **Caddy** for automatic Let's Encrypt HTTPS — on a single Google Cloud Compute Engine VM so anyone can scan a permanent QR code or connect a SIP softphone.

## 1. Create the Compute Engine VM and Firewall Rules

Replace `<PROJECT_ID>` with your Google Cloud project ID:

```bash
gcloud compute instances create sip-to-ai-vm \
  --project=<PROJECT_ID> \
  --zone=us-central1-a \
  --machine-type=e2-small \
  --image-family=ubuntu-2404-lts-amd64 \
  --image-project=ubuntu-os-cloud \
  --boot-disk-size=20GB \
  --tags=sip-to-ai \
  --quiet
```

Open HTTP/HTTPS (`80`/`443`) for Caddy + Web QR Dialer, and SIP/RTP (`5060/udp`, `10200-10300/udp`) for Asterisk:

```bash
gcloud compute firewall-rules create allow-sip-to-ai-web \
  --project=<PROJECT_ID> \
  --direction=INGRESS \
  --allow=tcp:80,tcp:443 \
  --target-tags=sip-to-ai \
  --source-ranges=0.0.0.0/0 \
  --quiet

gcloud compute firewall-rules create allow-sip-to-ai-voip \
  --project=<PROJECT_ID> \
  --direction=INGRESS \
  --allow=udp:5060,udp:10200-10300 \
  --target-tags=sip-to-ai \
  --source-ranges=0.0.0.0/0 \
  --quiet
```

Note the VM's external IP (`<VM_EXTERNAL_IP>`) printed by `instances create` (or retrieve it anytime with `gcloud compute instances describe sip-to-ai-vm --project=<PROJECT_ID> --zone=us-central1-a --format="value(networkInterfaces[0].accessConfigs[0].natIP)" --quiet`).

## 2. SSH into the VM and Install Docker + Compose

```bash
gcloud compute ssh sip-to-ai-vm --project=<PROJECT_ID> --zone=us-central1-a
```

Inside the VM, install Docker Engine and the Docker Compose plugin:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker
```

## 3. Copy the Repo and Configure `.env`

Clone or copy `sip-to-ai` onto the VM (for example via `git clone` or `gcloud compute scp --recurse`), then enter the project directory and create `.env`:

```bash
cd sip-to-ai
cp .env.example .env
```

Set your VM's external IP, automatic `sslip.io` domain (gives you a trusted Let's Encrypt HTTPS certificate with zero domain purchase), Gemini API key, and access token:

```bash
export PUBLIC_IP="<VM_EXTERNAL_IP>"

cat >> .env <<EOF
PUBLIC_DOMAIN=${PUBLIC_IP}.sslip.io
ASTERISK_EXTERNAL_IP=${PUBLIC_IP}
GEMINI_API_KEY=<YOUR_GEMINI_API_KEY>
WEB_ACCESS_TOKEN=<CHOOSE_A_SECRET_TOKEN>
WEB_MAX_CONCURRENT_CALLS=2
WEB_MAX_CALL_SECONDS=300
EOF
```

> **Tip:** If you own a custom domain, point an `A` record at `<VM_EXTERNAL_IP>` and set `PUBLIC_DOMAIN=voice.yourdomain.com` instead of `${PUBLIC_IP}.sslip.io`.

## 4. Launch the Full Stack with Automatic HTTPS

```bash
docker compose -f docker-compose.yml -f docker-compose.gcp.yml up -d --build
```

Check container status and Caddy certificate issuance:

```bash
docker compose -f docker-compose.yml -f docker-compose.gcp.yml ps
docker compose -f docker-compose.yml -f docker-compose.gcp.yml logs -f caddy
```

## 5. Call from Any Browser or SIP Softphone

- **Public Web QR Code (scan with any phone camera):**
  `https://<VM_EXTERNAL_IP>.sslip.io/qr`
- **Direct Web Dialer:**
  `https://<VM_EXTERNAL_IP>.sslip.io`
- **SIP Softphone (Baresip / Linphone):**
  - Account / SIP URI: `sip:1001@<VM_EXTERNAL_IP>`
  - Username: `1001` | Password: `1001pass` | Transport: `UDP` (`5060`)
  - Dial **`2001`** (Trivia), **`2002`** (Brutally Roast You), or **`2003`** (Lover) — plus **`2000`** (Echo) and **`2009`** (440 Hz Tone) for diagnostics.

## Keeping Costs & Quota Safe

- Keep `WEB_ACCESS_TOKEN` set so random scanners cannot open Gemini Live sessions; rotate it anytime to revoke old QR codes.
- Keep `WEB_MAX_CONCURRENT_CALLS` (default `2`) and `WEB_MAX_CALL_SECONDS` (default `300`) configured.
- Set a monthly GCP billing budget alert in the Google Cloud Console.

"""Self-contained HTML/CSS/JS templates for the Web QR Dialer and /qr page."""

from __future__ import annotations

import html
import io
import json

import segno

from sip_to_ai.features.hotlines import Hotline


def generate_qr_svg(url: str) -> str:
    """Generate a scalable, ISO-compliant inline SVG QR code using pure-Python segno."""
    qr = segno.make(url, error="l")
    buf = io.BytesIO()
    qr.save(
        buf,
        kind="svg",
        xmldecl=False,
        omitsize=True,
        border=4,
        dark="#000000",
        light="#ffffff",
    )
    return buf.getvalue().decode("utf-8")


def render_qr_html(
    share_url: str,
    hotlines: list[Hotline],
    *,
    token_protected: bool = False,
    room_id: str | None = None,
) -> str:
    """Render a scannable, printable QR code card page with Hotline Directory legend."""
    qr_svg = generate_qr_svg(share_url)
    escaped_url = html.escape(share_url, quote=True)
    if room_id:
        badge_text = f"Live Call Room · {html.escape(room_id)}"
        badge_cls = "badge-lock"
        subtitle = "Scan this QR code with any phone camera to join this live voice call with friends."
    else:
        badge_text = "Token-Protected Link" if token_protected else "Open Link"
        badge_cls = "badge-lock" if token_protected else "badge-open"
        subtitle = "Scan this QR code with any phone camera to open the live AI voice dialer."

    rows = []
    for h in hotlines:
        if not h.public:
            continue
        rows.append(
            f"<tr>"
            f"<td class='ext'>{html.escape(h.extension)}</td>"
            f"<td class='name'>{html.escape(h.name)}</td>"
            f"<td class='tag'>{html.escape(h.tagline)}</td>"
            f"</tr>"
        )
    hotline_rows = "\n".join(rows)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Add Friends to Join This Call — sip-to-ai Hotline</title>
<style>
  :root {{
    --bg: #0b1020;
    --panel: #131b31;
    --border: #253256;
    --text: #e8eefc;
    --muted: #93a4cc;
    --accent: #38bdf8;
    --green: #34d399;
    --amber: #fbbf24;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    min-height: 100vh;
    background: radial-gradient(circle at top, #172342 0%, var(--bg) 65%);
    color: var(--text);
    font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px;
  }}
  .card {{
    width: 100%;
    max-width: 560px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 20px;
    padding: 28px;
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
    text-align: center;
  }}
  h1 {{ margin: 0 0 6px; font-size: 1.65rem; letter-spacing: -0.02em; }}
  .sub {{ margin: 0 0 18px; color: var(--muted); font-size: 0.95rem; }}
  .pill {{
    display: inline-block;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 600;
    margin-bottom: 18px;
  }}
  .badge-lock {{ background: rgba(52, 211, 153, 0.16); color: var(--green); border: 1px solid rgba(52, 211, 153, 0.35); }}
  .badge-open {{ background: rgba(251, 191, 36, 0.14); color: var(--amber); border: 1px solid rgba(251, 191, 36, 0.35); }}
  .qr-wrap {{
    display: inline-block;
    background: #ffffff;
    padding: 16px;
    border-radius: 16px;
    margin: 4px auto 16px;
  }}
  .qr-wrap svg {{ display: block; width: 260px; height: 260px; max-width: 100%; shape-rendering: crispEdges; }}
  .url-box {{
    background: rgba(11, 16, 32, 0.7);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 10px 12px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 0.82rem;
    color: var(--accent);
    word-break: break-all;
    margin-bottom: 16px;
  }}
  .actions {{ display: flex; gap: 10px; justify-content: center; flex-wrap: wrap; margin-bottom: 22px; }}
  .btn {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 10px 16px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: #1b2747;
    color: var(--text);
    text-decoration: none;
    font-weight: 600;
    font-size: 0.9rem;
    cursor: pointer;
  }}
  .btn-primary {{ background: var(--accent); color: #08101f; border-color: transparent; }}
  .btn:hover {{ filter: brightness(1.08); }}
  h2 {{
    text-align: left;
    font-size: 0.85rem;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--muted);
    margin: 0 0 10px;
  }}
  table {{ width: 100%; border-collapse: collapse; text-align: left; font-size: 0.88rem; }}
  td {{ padding: 8px 6px; border-top: 1px solid var(--border); vertical-align: top; }}
  td.ext {{ font-family: ui-monospace, monospace; font-weight: 700; color: var(--accent); width: 54px; }}
  td.name {{ font-weight: 600; white-space: nowrap; padding-right: 10px; }}
  td.tag {{ color: var(--muted); }}
  @media print {{
    body {{ background: #fff; color: #000; padding: 0; }}
    .card {{ box-shadow: none; border: 2px solid #111; background: #fff; color: #000; }}
    .sub, td.tag, h2 {{ color: #333; }}
    .url-box {{ background: #f4f4f5; color: #111; border-color: #ccc; }}
    .actions {{ display: none; }}
    td {{ border-top-color: #ddd; }}
    td.ext {{ color: #000; }}
  }}
</style>
</head>
<body>
  <main class="card">
    <h1>Add Friends to Join This Call</h1>
    <p class="sub">{subtitle}</p>
    <div class="pill {badge_cls}">{badge_text}</div>
    <div class="qr-wrap">{qr_svg}</div>
    <div class="url-box" id="shareUrl">{escaped_url}</div>
    <div class="actions">
      <a class="btn btn-primary" href="{escaped_url}">Open Dialer</a>
      <button class="btn" type="button" onclick="navigator.clipboard && navigator.clipboard.writeText(document.getElementById('shareUrl').textContent)">Copy Link</button>
      <button class="btn" type="button" onclick="window.print()">Print Card</button>
    </div>
    <h2>Hotline Directory</h2>
    <table>
      <tbody>
        {hotline_rows}
      </tbody>
    </table>
  </main>
</body>
</html>
"""


def render_dialer_html(
    hotlines: list[Hotline],
    *,
    share_url: str = "",
    default_token: str = "",
    token_protected: bool = False,
    max_call_seconds: int = 300,
) -> str:
    """Render the self-contained retro-modern dark Web Dialer page (voice-only, no AI text)."""
    public_hotlines = [h for h in hotlines if h.public]
    hotlines_json = json.dumps([h.to_dict() for h in public_hotlines]).replace("</", "<\\/")
    default_token_json = json.dumps(default_token).replace("</", "<\\/")
    effective_share_url = share_url or "/"
    qr_svg = generate_qr_svg(effective_share_url)
    escaped_share_url = html.escape(effective_share_url, quote=True)
    share_badge_text = "Token-Protected Link" if token_protected else "Open Invite Link"
    share_badge_cls = "lock" if token_protected else "open"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<title>sip-to-ai Hotline Dialer</title>
<style>
  :root {{
    --bg: #090d1a;
    --panel: #11182c;
    --panel-2: #17213a;
    --border: #253459;
    --text: #eef3ff;
    --muted: #8fa3ce;
    --accent: #38bdf8;
    --accent-2: #818cf8;
    --green: #22c55e;
    --red: #ef4444;
    --amber: #f59e0b;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    min-height: 100vh;
    background: radial-gradient(circle at 20% 0%, #162244 0%, var(--bg) 55%);
    color: var(--text);
    font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    padding: 18px 14px 36px;
  }}
  .shell {{
    max-width: 960px;
    margin: 0 auto;
    display: grid;
    gap: 16px;
  }}
  .topbar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 10px;
  }}
  .led {{
    width: 11px;
    height: 11px;
    border-radius: 50%;
    background: var(--muted);
    box-shadow: 0 0 10px rgba(143, 163, 206, 0.4);
  }}
  .led.live {{ background: var(--green); box-shadow: 0 0 14px rgba(34, 197, 94, 0.85); }}
  .led.connecting {{ background: var(--amber); box-shadow: 0 0 14px rgba(245, 158, 11, 0.85); }}
  .brand h1 {{ margin: 0; font-size: 1.25rem; letter-spacing: -0.02em; }}
  .brand span {{ color: var(--muted); font-size: 0.85rem; }}
  .qr-link {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 14px;
    border-radius: 10px;
    background: var(--panel-2);
    border: 1px solid var(--border);
    color: var(--accent);
    text-decoration: none;
    font-weight: 600;
    font-size: 0.88rem;
  }}
  .qr-link:hover {{ border-color: var(--accent); }}
  .banner {{
    display: none;
    background: rgba(245, 158, 11, 0.14);
    border: 1px solid rgba(245, 158, 11, 0.45);
    color: #fde68a;
    padding: 12px 14px;
    border-radius: 12px;
    font-size: 0.88rem;
    line-height: 1.45;
  }}
  .banner.show {{ display: block; }}
  .banner code {{
    background: rgba(0, 0, 0, 0.35);
    padding: 2px 6px;
    border-radius: 5px;
    color: #fff;
  }}
  .grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
    align-items: start;
  }}
  @media (max-width: 820px) {{
    .grid {{ grid-template-columns: 1fr; }}
  }}
  .card {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 18px;
    padding: 18px;
    box-shadow: 0 18px 40px rgba(0, 0, 0, 0.32);
  }}
  .section-title {{
    margin: 0 0 12px;
    font-size: 0.78rem;
    text-transform: uppercase;
    letter-spacing: 0.09em;
    color: var(--muted);
  }}
  .hotlines {{
    display: grid;
    grid-template-columns: 1fr;
    gap: 11px;
  }}
  .hotline-btn {{
    text-align: left;
    background: var(--panel-2);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 15px 16px;
    color: var(--text);
    cursor: pointer;
    transition: border-color 0.15s, transform 0.1s, background 0.15s;
  }}
  .hotline-btn:hover {{ border-color: var(--accent); transform: translateY(-1px); }}
  .hotline-btn.active {{
    border-color: var(--accent);
    background: rgba(56, 189, 248, 0.12);
    box-shadow: inset 0 0 0 1px rgba(56, 189, 248, 0.35);
  }}
  .hl-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 5px; }}
  .hl-ext {{ font-family: ui-monospace, monospace; font-weight: 700; color: var(--accent); font-size: 1rem; }}
  .hl-badge {{
    font-size: 0.72rem;
    padding: 3px 8px;
    border-radius: 999px;
    background: rgba(129, 140, 248, 0.18);
    color: #c7d2fe;
  }}
  .hl-name {{ font-weight: 700; font-size: 1.05rem; margin-bottom: 4px; }}
  .hl-tag {{ color: var(--muted); font-size: 0.84rem; line-height: 1.35; }}

  /* Retro LCD + Waveform */
  .lcd {{
    background: #060b14;
    border: 1px solid #1f3557;
    border-radius: 14px;
    padding: 12px 14px;
    margin-bottom: 14px;
  }}
  .lcd-row {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
    margin-bottom: 6px;
  }}
  .lcd-ext {{
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 1.65rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    color: #7dd3fc;
  }}
  .lcd-timer {{
    font-family: ui-monospace, monospace;
    font-size: 0.95rem;
    color: var(--green);
  }}
  .lcd-status {{
    font-size: 0.83rem;
    color: var(--muted);
    margin-bottom: 10px;
    min-height: 1.2em;
  }}
  canvas#wave {{
    width: 100%;
    height: 68px;
    display: block;
    border-radius: 8px;
    background: #091122;
  }}

  /* Touch-tone keypad */
  .keypad {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 9px;
    margin-bottom: 14px;
  }}
  .key {{
    background: linear-gradient(180deg, #1d2a49 0%, #141d35 100%);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 11px 6px;
    color: var(--text);
    cursor: pointer;
    display: flex;
    flex-direction: column;
    align-items: center;
    user-select: none;
    transition: transform 0.06s, border-color 0.12s;
  }}
  .key:active {{ transform: scale(0.96); border-color: var(--accent); }}
  .key .digit {{ font-size: 1.2rem; font-weight: 700; line-height: 1.1; }}
  .key .letters {{ font-size: 0.65rem; letter-spacing: 0.12em; color: var(--muted); margin-top: 2px; }}

  .call-controls {{
    display: grid;
    grid-template-columns: 1fr auto auto;
    gap: 9px;
  }}
  .btn-call {{
    padding: 13px 16px;
    border: none;
    border-radius: 12px;
    font-size: 1rem;
    font-weight: 700;
    cursor: pointer;
    color: #04130a;
    background: var(--green);
  }}
  .btn-call.hangup {{ background: var(--red); color: #fff; }}
  .btn-sub {{
    padding: 12px 14px;
    border-radius: 12px;
    border: 1px solid var(--border);
    background: var(--panel-2);
    color: var(--text);
    font-weight: 600;
    font-size: 0.88rem;
    cursor: pointer;
  }}
  .btn-sub.muted {{ border-color: var(--amber); color: var(--amber); }}

  .recap {{
    display: none;
    margin-top: 14px;
    background: rgba(56, 189, 248, 0.09);
    border: 1px solid rgba(56, 189, 248, 0.38);
    border-radius: 14px;
    padding: 14px;
  }}
  .recap.show {{ display: block; }}
  .recap h3 {{ margin: 0 0 6px; font-size: 0.96rem; color: var(--accent); }}
  .recap p {{ margin: 4px 0; font-size: 0.86rem; color: var(--text); }}

  .invite-card {{
    display: flex;
    align-items: center;
    gap: 20px;
    flex-wrap: wrap;
    transition: border-color 0.2s, box-shadow 0.2s;
  }}
  .invite-card.live-room {{
    border-color: rgba(34, 197, 94, 0.55);
    box-shadow: 0 18px 40px rgba(0, 0, 0, 0.32), 0 0 0 1px rgba(34, 197, 94, 0.25);
  }}
  .invite-qr {{
    background: #ffffff;
    padding: 12px;
    border-radius: 14px;
    flex-shrink: 0;
  }}
  .invite-qr svg {{
    display: block;
    width: 200px;
    height: 200px;
    max-width: 100%;
    shape-rendering: crispEdges;
  }}
  .invite-body {{
    flex: 1;
    min-width: 220px;
  }}
  .invite-body h3 {{
    margin: 0 0 6px;
    font-size: 1.1rem;
    letter-spacing: -0.01em;
  }}
  .invite-body p {{
    margin: 0 0 12px;
    color: var(--muted);
    font-size: 0.88rem;
    line-height: 1.45;
  }}
  .invite-pill {{
    display: inline-block;
    padding: 3px 10px;
    border-radius: 999px;
    font-size: 0.72rem;
    font-weight: 600;
    margin-bottom: 10px;
  }}
  .invite-pill.lock {{ background: rgba(52, 211, 153, 0.16); color: var(--green); border: 1px solid rgba(52, 211, 153, 0.35); }}
  .invite-pill.open {{ background: rgba(251, 191, 36, 0.14); color: var(--amber); border: 1px solid rgba(251, 191, 36, 0.35); }}
  .invite-url {{
    background: #060b14;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 8px 10px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 0.8rem;
    color: var(--accent);
    word-break: break-all;
    margin-bottom: 12px;
  }}
  .invite-actions {{
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }}
</style>
</head>
<body>
  <div class="shell">
    <header class="topbar">
      <div class="brand">
        <div class="led" id="statusLed"></div>
        <div>
          <h1>sip-to-ai Hotline Dialer</h1>
          <span>Pick a persona and call live by voice</span>
        </div>
      </div>
      <a class="qr-link" id="qrLink" href="/qr">Full-Screen QR</a>
    </header>

    <div class="banner" id="httpsBanner">
      <strong>Microphone unavailable on plain HTTP.</strong> Mobile browsers require HTTPS (or <code>localhost</code>) for mic access.
      Open this dialer over HTTPS or scan the QR code from <code>/qr</code>.
    </div>

    <div class="grid">
      <section class="card">
        <h2 class="section-title">Choose a Persona</h2>
        <div class="hotlines" id="hotlineGrid"></div>
      </section>

      <section class="card">
        <h2 class="section-title">Touch-Tone Phone</h2>
        <div class="lcd">
          <div class="lcd-row">
            <div class="lcd-ext" id="dialDisplay">2001</div>
            <div class="lcd-timer" id="callTimer">00:00</div>
          </div>
          <div class="lcd-status" id="callStatus">Ready &middot; Trivia</div>
          <canvas id="wave" width="420" height="68"></canvas>
        </div>

        <div class="keypad" id="keypad"></div>

        <div class="call-controls">
          <button class="btn-call" id="callBtn" type="button">Call</button>
          <button class="btn-sub" id="muteBtn" type="button" disabled>Mute</button>
          <button class="btn-sub" id="clearBtn" type="button">Clear</button>
        </div>

        <div class="recap" id="recapCard">
          <h3 id="recapTitle">Call Ended</h3>
          <p id="recapMeta"></p>
        </div>
      </section>
    </div>

    <section class="card invite-card" id="inviteCard">
      <div class="invite-qr" id="inviteQr" aria-label="QR code to add friends to join this call">{qr_svg}</div>
      <div class="invite-body">
        <h2 class="section-title">Add Friends to Join This Call</h2>
        <h3 id="inviteHeading">Scan the QR code to join</h3>
        <p id="inviteDesc">Start a call on your laptop or phone, then let friends scan this QR code to join the exact same live voice call with you and the AI.</p>
        <span class="invite-pill {share_badge_cls}" id="invitePill">{share_badge_text}</span>
        <div class="invite-url" id="inviteUrl">{escaped_share_url}</div>
        <div class="invite-actions">
          <button class="btn-sub" id="copyInviteBtn" type="button">Copy Invite Link</button>
          <a class="qr-link" id="qrCardLink" href="/qr">Open Printable QR</a>
        </div>
      </div>
    </section>
  </div>

<script>
(() => {{
  const HOTLINES = {hotlines_json};
  const DEFAULT_TOKEN = {default_token_json};
  const MAX_CALL_SECONDS = {int(max_call_seconds)};
  const DTMF_FREQS = {{
    "1": [697, 1209], "2": [697, 1336], "3": [697, 1477],
    "4": [770, 1209], "5": [770, 1336], "6": [770, 1477],
    "7": [852, 1209], "8": [852, 1336], "9": [852, 1477],
    "*": [941, 1209], "0": [941, 1336], "#": [941, 1477]
  }};
  const KEY_LAYOUT = [
    ["1", ""], ["2", "ABC"], ["3", "DEF"],
    ["4", "GHI"], ["5", "JKL"], ["6", "MNO"],
    ["7", "PQRS"], ["8", "TUV"], ["9", "WXYZ"],
    ["*", ""], ["0", "+"], ["#", ""]
  ];

  const params = new URLSearchParams(window.location.search);
  const accessToken = params.get("token") || DEFAULT_TOKEN || "";
  const invitedRoomId = (params.get("room") || "").trim();
  const qrLinkEl = document.getElementById("qrLink");
  const qrCardLinkEl = document.getElementById("qrCardLink");
  const inviteCardEl = document.getElementById("inviteCard");
  const inviteQrEl = document.getElementById("inviteQr");
  const inviteHeadingEl = document.getElementById("inviteHeading");
  const inviteDescEl = document.getElementById("inviteDesc");
  const invitePillEl = document.getElementById("invitePill");
  const inviteUrlEl = document.getElementById("inviteUrl");
  const copyInviteBtn = document.getElementById("copyInviteBtn");

  function buildQrPageHref(roomId, ext) {{
    const q = new URLSearchParams();
    if (roomId) q.set("room", roomId);
    if (ext) q.set("ext", ext);
    if (accessToken) q.set("token", accessToken);
    const qs = q.toString();
    return qs ? `/qr?${{qs}}` : "/qr";
  }}

  function updateQrLinks(roomId, ext) {{
    const href = buildQrPageHref(roomId, ext);
    if (qrLinkEl) qrLinkEl.href = href;
    if (qrCardLinkEl) qrCardLinkEl.href = href;
  }}

  updateQrLinks(invitedRoomId, params.get("ext") || "");

  if (copyInviteBtn && inviteUrlEl) {{
    copyInviteBtn.onclick = async () => {{
      const urlText = inviteUrlEl.textContent.trim();
      try {{
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          await navigator.clipboard.writeText(urlText);
        }}
        copyInviteBtn.textContent = "Link Copied!";
        setTimeout(() => {{ copyInviteBtn.textContent = "Copy Invite Link"; }}, 1800);
      }} catch (_) {{
        copyInviteBtn.textContent = "Copy Failed";
        setTimeout(() => {{ copyInviteBtn.textContent = "Copy Invite Link"; }}, 1800);
      }}
    }};
  }}

  const isLocalhost = ["localhost", "127.0.0.1", "::1"].includes(window.location.hostname);
  if (!navigator.mediaDevices || (!window.isSecureContext && !isLocalhost)) {{
    document.getElementById("httpsBanner").classList.add("show");
  }}

  const hotlineGrid = document.getElementById("hotlineGrid");
  const keypadEl = document.getElementById("keypad");
  const dialDisplay = document.getElementById("dialDisplay");
  const callTimerEl = document.getElementById("callTimer");
  const callStatusEl = document.getElementById("callStatus");
  const statusLed = document.getElementById("statusLed");
  const callBtn = document.getElementById("callBtn");
  const muteBtn = document.getElementById("muteBtn");
  const clearBtn = document.getElementById("clearBtn");
  const recapCard = document.getElementById("recapCard");
  const recapTitle = document.getElementById("recapTitle");
  const recapMeta = document.getElementById("recapMeta");
  const canvas = document.getElementById("wave");
  const ctx2d = canvas.getContext("2d");

  let selectedExt = params.get("ext") || "2001";
  let activeRoomId = invitedRoomId;
  let activeParticipants = 0;
  let ws = null;
  let audioCtx = null;
  let micStream = null;
  let micSource = null;
  let micProcessor = null;
  let isMuted = false;
  let inCall = false;
  let outputSampleRate = 24000;
  let nextPlayTime = 0;
  let activeSources = [];
  let timerHandle = null;
  let callStartMs = 0;
  let micLevel = 0;
  let aiLevel = 0;
  let waveHistory = new Array(60).fill(0);

  function findHotline(ext) {{
    return HOTLINES.find(h => h.extension === ext) || null;
  }}

  function setStatus(text, ledMode = "") {{
    callStatusEl.textContent = text;
    statusLed.className = "led" + (ledMode ? " " + ledMode : "");
  }}

  function formatTime(sec) {{
    const m = String(Math.floor(sec / 60)).padStart(2, "0");
    const s = String(Math.floor(sec % 60)).padStart(2, "0");
    return `${{m}}:${{s}}`;
  }}

  function renderHotlines() {{
    hotlineGrid.innerHTML = "";
    for (const h of HOTLINES) {{
      if (h.public === false) continue;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "hotline-btn" + (h.extension === selectedExt ? " active" : "");
      btn.innerHTML = `
        <div class="hl-head">
          <span class="hl-ext">${{h.extension}}</span>
          <span class="hl-badge">${{h.badge || h.provider}}</span>
        </div>
        <div class="hl-name">${{h.name}}</div>
        <div class="hl-tag">${{h.tagline}}</div>
      `;
      btn.onclick = () => {{
        if (inCall) return;
        selectedExt = h.extension;
        dialDisplay.textContent = selectedExt;
        setStatus(`Ready · ${{h.name}}`);
        renderHotlines();
      }};
      hotlineGrid.appendChild(btn);
    }}
  }}

  function ensureAudioContext() {{
    if (!audioCtx) {{
      const AC = window.AudioContext || window.webkitAudioContext;
      audioCtx = new AC();
    }}
    if (audioCtx.state === "suspended") {{
      audioCtx.resume();
    }}
    return audioCtx;
  }}

  function playDtmfTone(digit) {{
    const pair = DTMF_FREQS[digit];
    if (!pair) return;
    try {{
      const ctx = ensureAudioContext();
      const now = ctx.currentTime;
      const gain = ctx.createGain();
      gain.gain.setValueAtTime(0.08, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.14);
      gain.connect(ctx.destination);
      for (const freq of pair) {{
        const osc = ctx.createOscillator();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now);
        osc.connect(gain);
        osc.start(now);
        osc.stop(now + 0.15);
      }}
    }} catch (_) {{}}
  }}

  function renderKeypad() {{
    keypadEl.innerHTML = "";
    for (const [digit, letters] of KEY_LAYOUT) {{
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "key";
      btn.innerHTML = `<span class="digit">${{digit}}</span><span class="letters">${{letters}}</span>`;
      btn.onclick = () => {{
        playDtmfTone(digit);
        if (inCall && ws && ws.readyState === WebSocket.OPEN) {{
          ws.send(JSON.stringify({{ type: "dtmf", digit }}));
        }} else {{
          const cur = dialDisplay.textContent.trim();
          selectedExt = (cur.length >= 4 ? digit : cur + digit);
          dialDisplay.textContent = selectedExt;
          const h = findHotline(selectedExt);
          setStatus(h ? `Ready · ${{h.name}}` : `Extension ${{selectedExt}}`);
          renderHotlines();
        }}
      }};
      keypadEl.appendChild(btn);
    }}
  }}

  function flushPlayback() {{
    for (const src of activeSources) {{
      try {{ src.stop(); }} catch (_) {{}}
    }}
    activeSources = [];
    nextPlayTime = 0;
    aiLevel = 0;
  }}

  function playPcm16(arrayBuffer) {{
    if (!audioCtx) return;
    const view = new Int16Array(arrayBuffer);
    if (view.length === 0) return;

    const floatData = new Float32Array(view.length);
    let sumSq = 0;
    for (let i = 0; i < view.length; i++) {{
      const v = view[i] / 32768;
      floatData[i] = v;
      sumSq += v * v;
    }}
    aiLevel = Math.min(1, Math.sqrt(sumSq / view.length) * 3.5);

    const buf = audioCtx.createBuffer(1, floatData.length, outputSampleRate);
    buf.copyToChannel(floatData, 0);
    const src = audioCtx.createBufferSource();
    src.buffer = buf;
    src.connect(audioCtx.destination);

    const now = audioCtx.currentTime;
    if (nextPlayTime < now + 0.015) {{
      nextPlayTime = now + 0.025;
    }}
    src.start(nextPlayTime);
    nextPlayTime += buf.duration;
    activeSources.push(src);
    src.onended = () => {{
      const idx = activeSources.indexOf(src);
      if (idx !== -1) activeSources.splice(idx, 1);
      if (activeSources.length === 0) aiLevel = 0;
    }};
  }}

  function downsampleTo16kPcm16(floatSamples, inputRate) {{
    const targetRate = 16000;
    if (inputRate === targetRate) {{
      const out = new Int16Array(floatSamples.length);
      for (let i = 0; i < floatSamples.length; i++) {{
        const s = Math.max(-1, Math.min(1, floatSamples[i]));
        out[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
      }}
      return out.buffer;
    }}
    const ratio = inputRate / targetRate;
    const outLen = Math.max(1, Math.floor(floatSamples.length / ratio));
    const out = new Int16Array(outLen);
    for (let i = 0; i < outLen; i++) {{
      const start = Math.floor(i * ratio);
      const end = Math.min(floatSamples.length, Math.floor((i + 1) * ratio));
      let acc = 0;
      let count = 0;
      for (let j = start; j < end; j++) {{
        acc += floatSamples[j];
        count++;
      }}
      const avg = count ? acc / count : floatSamples[start];
      const clamped = Math.max(-1, Math.min(1, avg));
      out[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7FFF;
    }}
    return out.buffer;
  }}

  async function startCall() {{
    const ext = (dialDisplay.textContent || selectedExt || "2001").trim();
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {{
      document.getElementById("httpsBanner").classList.add("show");
      setStatus("Microphone unavailable — open over HTTPS or localhost");
      return;
    }}

    recapCard.classList.remove("show");
    setStatus(`Connecting to ${{ext}}...`, "connecting");
    callBtn.disabled = true;

    try {{
      const ctx = ensureAudioContext();
      micStream = await navigator.mediaDevices.getUserMedia({{
        audio: {{
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1
        }}
      }});

      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      let wsUrl = `${{proto}}//${{window.location.host}}/ws/call?ext=${{encodeURIComponent(ext)}}`;
      if (activeRoomId) {{
        wsUrl += `&room=${{encodeURIComponent(activeRoomId)}}`;
      }}
      if (accessToken) {{
        wsUrl += `&token=${{encodeURIComponent(accessToken)}}`;
      }}

      ws = new WebSocket(wsUrl);
      ws.binaryType = "arraybuffer";
      let lastServerError = "";
      let callConnected = false;

      ws.onopen = () => {{
        inCall = true;
        isMuted = false;
        muteBtn.disabled = false;
        muteBtn.textContent = "Mute";
        muteBtn.classList.remove("muted");
        callBtn.disabled = false;
        callBtn.textContent = "Hang Up";
        callBtn.classList.add("hangup");
        callStartMs = Date.now();
        callTimerEl.textContent = "00:00";
        timerHandle = setInterval(() => {{
          const elapsed = Math.floor((Date.now() - callStartMs) / 1000);
          callTimerEl.textContent = `${{formatTime(elapsed)}} / ${{formatTime(MAX_CALL_SECONDS)}}`;
        }}, 500);

        micSource = ctx.createMediaStreamSource(micStream);
        micProcessor = ctx.createScriptProcessor(2048, 1, 1);
        micProcessor.onaudioprocess = (ev) => {{
          if (!inCall || !ws || ws.readyState !== WebSocket.OPEN) return;
          const input = ev.inputBuffer.getChannelData(0);
          if (isMuted) {{
            micLevel = 0;
            return;
          }}
          let sumSq = 0;
          for (let i = 0; i < input.length; i++) sumSq += input[i] * input[i];
          micLevel = Math.min(1, Math.sqrt(sumSq / input.length) * 4.5);
          ws.send(downsampleTo16kPcm16(input, ctx.sampleRate));
        }};
        micSource.connect(micProcessor);
        micProcessor.connect(ctx.destination);
      }};

      function applyRoomInfo(msg) {{
        if (msg.roomId) activeRoomId = msg.roomId;
        if (typeof msg.participants === "number") activeParticipants = msg.participants;
        if (msg.qrSvg && inviteQrEl) inviteQrEl.innerHTML = msg.qrSvg;
        if (msg.inviteUrl && inviteUrlEl) inviteUrlEl.textContent = msg.inviteUrl;
        if (inviteCardEl) inviteCardEl.classList.add("live-room");
        if (inviteHeadingEl) {{
          inviteHeadingEl.textContent = "Scan QR to join THIS live call";
        }}
        if (inviteDescEl) {{
          inviteDescEl.textContent = "Friends who scan this QR code join your active voice room and talk with you and the AI together.";
        }}
        if (invitePillEl) {{
          const count = activeParticipants || 1;
          invitePillEl.className = "invite-pill lock";
          invitePillEl.textContent = `Live Room ${{activeRoomId}} · ${{count}} ${{count === 1 ? "person" : "people"}} in call`;
        }}
        updateQrLinks(activeRoomId, msg.extension || selectedExt);
      }}

      ws.onmessage = (ev) => {{
        if (ev.data instanceof ArrayBuffer) {{
          playPcm16(ev.data);
          return;
        }}
        let msg = null;
        try {{ msg = JSON.parse(ev.data); }} catch (_) {{ return; }}
        if (msg.type === "audio_format" && msg.sampleRate) {{
          outputSampleRate = msg.sampleRate;
        }} else if (msg.type === "interrupt") {{
          flushPlayback();
        }} else if (msg.type === "room") {{
          applyRoomInfo(msg);
          const h = findHotline(msg.extension || selectedExt);
          const label = (h && h.name) || msg.hotlineName || selectedExt;
          const count = msg.participants || 1;
          setStatus(`Live · ${{label}} · ${{count}} ${{count === 1 ? "person" : "people"}} in call`, "live");
        }} else if (msg.type === "status") {{
          if (msg.state === "connected" && msg.hotline) {{
            callConnected = true;
            applyRoomInfo(msg);
            const count = msg.participants || 1;
            setStatus(`Live · ${{msg.hotline.name}} · ${{count}} ${{count === 1 ? "person" : "people"}} in call`, "live");
          }} else if (msg.state === "timeout") {{
            setStatus(msg.message || "Maximum call duration reached.");
          }}
        }} else if (msg.type === "summary") {{
          showRecap(msg);
        }} else if (msg.type === "error") {{
          lastServerError = msg.message || "Call error";
          setStatus(lastServerError);
        }}
      }};

      ws.onclose = (ev) => {{
        const reason = lastServerError || ev.reason || (ev.code === 4401 ? "Invalid access token" : ev.code === 4429 ? "All lines busy" : "Call ended");
        cleanupCall(reason, callConnected);
      }};

      ws.onerror = () => {{
        setStatus("Connection error");
      }};
    }} catch (err) {{
      cleanupCall(err && err.message ? err.message : "Could not access microphone");
    }}
  }}

  function showRecap(summary) {{
    recapTitle.textContent = `${{summary.hotlineName || "Hotline"}} (${{summary.extension || selectedExt}})`;
    const dur = formatTime(summary.durationSeconds || 0);
    const keys = summary.dtmfDigits ? ` · Keys: ${{summary.dtmfDigits}}` : "";
    recapMeta.textContent = `Call duration: ${{dur}}${{keys}}`;
    recapCard.classList.add("show");
  }}

  function cleanupCall(reasonText = "Ready", showSummaryOnDrop = false) {{
    const wasInCall = inCall;
    inCall = false;
    if (timerHandle) {{ clearInterval(timerHandle); timerHandle = null; }}
    if (micProcessor) {{ try {{ micProcessor.disconnect(); }} catch (_) {{}} micProcessor = null; }}
    if (micSource) {{ try {{ micSource.disconnect(); }} catch (_) {{}} micSource = null; }}
    if (micStream) {{ micStream.getTracks().forEach(t => t.stop()); micStream = null; }}
    flushPlayback();
    micLevel = 0;
    if (ws) {{
      const oldWs = ws;
      ws = null;
      if (oldWs.readyState === WebSocket.OPEN) {{
        try {{ oldWs.send(JSON.stringify({{ type: "hangup" }})); }} catch (_) {{}}
        oldWs.close();
      }}
    }}
    callBtn.disabled = false;
    callBtn.textContent = invitedRoomId ? "Join Live Call" : "Call";
    callBtn.classList.remove("hangup");
    if (inviteCardEl) inviteCardEl.classList.remove("live-room");
    if (!invitedRoomId) activeRoomId = "";
    activeParticipants = 0;
    muteBtn.disabled = true;
    muteBtn.classList.remove("muted");
    setStatus(reasonText);
    if (wasInCall && showSummaryOnDrop && !recapCard.classList.contains("show")) {{
      const h = findHotline(selectedExt);
      showRecap({{
        hotlineName: h ? h.name : "Hotline",
        extension: selectedExt,
        durationSeconds: Math.floor((Date.now() - callStartMs) / 1000)
      }});
    }}
  }}

  callBtn.onclick = () => {{
    if (inCall) {{
      cleanupCall("Hung up");
    }} else {{
      startCall();
    }}
  }};

  muteBtn.onclick = () => {{
    isMuted = !isMuted;
    muteBtn.textContent = isMuted ? "Unmute" : "Mute";
    muteBtn.classList.toggle("muted", isMuted);
  }};

  clearBtn.onclick = () => {{
    if (inCall) return;
    selectedExt = "2001";
    dialDisplay.textContent = selectedExt;
    const h = findHotline(selectedExt);
    setStatus(h ? `Ready · ${{h.name}}` : "Ready");
    renderHotlines();
  }};

  function drawWave() {{
    const level = Math.max(micLevel, aiLevel);
    waveHistory.push(level);
    waveHistory.shift();

    const w = canvas.width;
    const h = canvas.height;
    ctx2d.clearRect(0, 0, w, h);

    ctx2d.strokeStyle = "rgba(56, 189, 248, 0.16)";
    ctx2d.beginPath();
    ctx2d.moveTo(0, h / 2);
    ctx2d.lineTo(w, h / 2);
    ctx2d.stroke();

    const barW = w / waveHistory.length;
    for (let i = 0; i < waveHistory.length; i++) {{
      const amp = Math.max(0.05, waveHistory[i]);
      const barH = amp * (h - 10);
      ctx2d.fillStyle = aiLevel > micLevel ? "#38bdf8" : "#34d399";
      ctx2d.fillRect(i * barW + 1, (h - barH) / 2, Math.max(2, barW - 2), barH);
    }}
    requestAnimationFrame(drawWave);
  }}

  dialDisplay.textContent = selectedExt;
  const initialHotline = findHotline(selectedExt);
  if (invitedRoomId) {{
    callBtn.textContent = "Join Live Call";
    setStatus(`Invited to room ${{invitedRoomId}} · ${{initialHotline ? initialHotline.name : selectedExt}}`);
    if (invitePillEl) {{
      invitePillEl.className = "invite-pill lock";
      invitePillEl.textContent = `Invited to Live Room ${{invitedRoomId}}`;
    }}
  }} else {{
    setStatus(initialHotline ? `Ready · ${{initialHotline.name}}` : `Extension ${{selectedExt}}`);
  }}
  renderHotlines();
  renderKeypad();
  drawWave();
}})();
</script>
</body>
</html>
"""

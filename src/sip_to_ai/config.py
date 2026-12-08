"""Environment-based configuration for sip-to-ai."""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass

DEFAULT_SYSTEM_INSTRUCTION = (
    "You are a helpful, concise voice assistant answering a phone call. "
    "Keep responses natural, clear, and brief so they sound great over speech."
)

VALID_AI_PROVIDERS = frozenset({"echo", "tone", "gemini"})


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in {"1", "true", "yes", "on"}:
        return True
    if val in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value: {raw!r}")


def detect_advertise_ip(listen_host: str = "0.0.0.0") -> str:
    """Resolve an IPv4 address suitable for SDP c= lines."""
    if listen_host and listen_host not in ("0.0.0.0", "::", ""):
        return listen_host

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass

    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip:
            return ip
    except OSError:
        pass

    return "127.0.0.1"


@dataclass(frozen=True, slots=True)
class Config:
    """Runtime configuration loaded from environment variables."""

    sip_listen_host: str = "0.0.0.0"
    sip_listen_port: int = 5070
    rtp_advertise_ip: str = ""
    rtp_port_min: int = 10000
    rtp_port_max: int = 10100
    ai_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_live_model: str = "gemini-2.5-flash-native-audio-preview-12-2025"
    gemini_live_voice: str = "Aoede"
    gemini_system_instruction: str = DEFAULT_SYSTEM_INSTRUCTION
    log_level: str = "INFO"

    # Web QR Dialer settings
    web_enabled: bool = True
    web_host: str = "0.0.0.0"
    web_port: int = 8080
    web_public_url: str = ""
    web_access_token: str = ""
    web_max_concurrent_calls: int = 2
    web_max_call_seconds: int = 300

    def resolved_advertise_ip(self) -> str:
        """Return explicit RTP_ADVERTISE_IP or auto-detected IP."""
        if self.rtp_advertise_ip.strip():
            return self.rtp_advertise_ip.strip()
        return detect_advertise_ip(self.sip_listen_host)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Config:
        """Load configuration from environment variables (defaults to os.environ)."""
        source = os.environ if env is None else env

        def _get_str(key: str, default: str) -> str:
            val = source.get(key)
            if val is None or val.strip() == "":
                return default
            return val.strip()

        def _get_int(key: str, default: int) -> int:
            raw = source.get(key)
            if raw is None or raw.strip() == "":
                return default
            return int(raw.strip())

        provider = _get_str("AI_PROVIDER", "gemini").lower()
        if provider not in VALID_AI_PROVIDERS:
            raise ValueError(
                f"Unsupported AI_PROVIDER={provider!r}. "
                f"Expected one of: {', '.join(sorted(VALID_AI_PROVIDERS))}."
            )

        rtp_min = _get_int("RTP_PORT_MIN", 10000)
        rtp_max = _get_int("RTP_PORT_MAX", 10100)
        if rtp_min < 1024 or rtp_max > 65535 or rtp_min > rtp_max:
            raise ValueError(
                f"Invalid RTP port range: RTP_PORT_MIN={rtp_min}, RTP_PORT_MAX={rtp_max}."
            )

        web_max_calls = _get_int("WEB_MAX_CONCURRENT_CALLS", 2)
        if web_max_calls < 1:
            raise ValueError(f"WEB_MAX_CONCURRENT_CALLS must be >= 1, got {web_max_calls}")

        web_max_seconds = _get_int("WEB_MAX_CALL_SECONDS", 300)
        if web_max_seconds < 1:
            raise ValueError(f"WEB_MAX_CALL_SECONDS must be >= 1, got {web_max_seconds}")

        web_port_raw = source.get("WEB_PORT")
        if web_port_raw is None or web_port_raw.strip() == "":
            web_port_raw = source.get("PORT")
        web_port = int(web_port_raw.strip()) if web_port_raw and web_port_raw.strip() else 8080

        return cls(
            sip_listen_host=_get_str("SIP_LISTEN_HOST", "0.0.0.0"),
            sip_listen_port=_get_int("SIP_LISTEN_PORT", 5070),
            rtp_advertise_ip=source.get("RTP_ADVERTISE_IP", "").strip(),
            rtp_port_min=rtp_min,
            rtp_port_max=rtp_max,
            ai_provider=provider,
            gemini_api_key=source.get("GEMINI_API_KEY", "").strip(),
            gemini_live_model=_get_str(
                "GEMINI_LIVE_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025"
            ),
            gemini_live_voice=_get_str("GEMINI_LIVE_VOICE", "Aoede"),
            gemini_system_instruction=_get_str(
                "GEMINI_SYSTEM_INSTRUCTION", DEFAULT_SYSTEM_INSTRUCTION
            ),
            log_level=_get_str("LOG_LEVEL", "INFO").upper(),
            web_enabled=_parse_bool(source.get("WEB_ENABLED"), True),
            web_host=_get_str("WEB_HOST", "0.0.0.0"),
            web_port=web_port,
            web_public_url=source.get("WEB_PUBLIC_URL", "").strip().rstrip("/"),
            web_access_token=source.get("WEB_ACCESS_TOKEN", "").strip(),
            web_max_concurrent_calls=web_max_calls,
            web_max_call_seconds=web_max_seconds,
        )

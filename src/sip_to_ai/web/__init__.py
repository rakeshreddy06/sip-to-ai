"""Interactive Web QR Dialer HTTP + WebSocket server."""

from .server import WS_CLOSE_TOO_MANY_CALLS, WS_CLOSE_UNAUTHORIZED, WebDialerServer
from .ui import generate_qr_svg, render_dialer_html, render_qr_html

__all__ = [
    "WS_CLOSE_TOO_MANY_CALLS",
    "WS_CLOSE_UNAUTHORIZED",
    "WebDialerServer",
    "generate_qr_svg",
    "render_dialer_html",
    "render_qr_html",
]

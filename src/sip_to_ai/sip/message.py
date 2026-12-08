"""Pure-Python SIP message parser and serializer (RFC 3261 subset)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Compact SIP header forms (RFC 3261 Section 20)
COMPACT_HEADERS: dict[str, str] = {
    "i": "Call-ID",
    "m": "Contact",
    "e": "Content-Encoding",
    "l": "Content-Length",
    "c": "Content-Type",
    "f": "From",
    "s": "Subject",
    "k": "Supported",
    "t": "To",
    "v": "Via",
}

_SIP_USER_RE = re.compile(r"sips?:([^@;>\s]+)@", re.IGNORECASE)
_CSEQ_RE = re.compile(r"^\s*(\d+)\s+([A-Za-z0-9!#$%&'*+\-.^_`|~]+)\s*$")


def _canonical_name(name: str) -> str:
    lower = name.strip().lower()
    if lower in COMPACT_HEADERS:
        return COMPACT_HEADERS[lower]
    return name.strip()


@dataclass(slots=True)
class SIPMessage:
    """Represents a parsed SIP request or response."""

    is_request: bool
    method: str = ""
    uri: str = ""
    status_code: int = 0
    reason: str = ""
    version: str = "SIP/2.0"
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""

    def get_headers(self, name: str) -> list[str]:
        target = _canonical_name(name).lower()
        return [val for hdr, val in self.headers if _canonical_name(hdr).lower() == target]

    def get_header(self, name: str) -> str | None:
        values = self.get_headers(name)
        return values[0] if values else None

    @property
    def call_id(self) -> str:
        return (self.get_header("Call-ID") or "").strip()

    @property
    def from_header(self) -> str:
        return (self.get_header("From") or "").strip()

    @property
    def to_header(self) -> str:
        return (self.get_header("To") or "").strip()

    @property
    def cseq(self) -> str:
        return (self.get_header("CSeq") or "").strip()

    @property
    def cseq_parts(self) -> tuple[int, str]:
        match = _CSEQ_RE.match(self.cseq)
        if not match:
            return (0, "")
        return (int(match.group(1)), match.group(2).upper())

    @property
    def via_headers(self) -> list[str]:
        return self.get_headers("Via")

    @property
    def content_type(self) -> str:
        return (self.get_header("Content-Type") or "").strip()

    def extract_extension(self) -> str:
        """Extract the dialed user/extension from the Request-URI (fallback: To header)."""
        for candidate in (self.uri, self.to_header):
            if not candidate:
                continue
            match = _SIP_USER_RE.search(candidate)
            if match:
                return match.group(1).strip()
        return ""


def parse_sip_message(data: bytes | str) -> SIPMessage:
    """Parse a raw SIP UDP datagram into a SIPMessage."""
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    if not raw.strip():
        raise ValueError("Empty SIP message")

    sep = b"\r\n\r\n"
    sep_idx = raw.find(sep)
    if sep_idx == -1:
        sep = b"\n\n"
        sep_idx = raw.find(sep)

    if sep_idx != -1:
        header_block = raw[:sep_idx].decode("utf-8", errors="replace")
        body = raw[sep_idx + len(sep) :]
    else:
        header_block = raw.decode("utf-8", errors="replace")
        body = b""

    lines = header_block.splitlines()
    if not lines:
        raise ValueError("Missing SIP start line")

    start_line = lines[0].strip()
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        if not line:
            continue
        if line[0] in (" ", "\t") and headers:
            prev_name, prev_val = headers[-1]
            headers[-1] = (prev_name, f"{prev_val} {line.strip()}")
            continue
        if ":" not in line:
            raise ValueError(f"Malformed SIP header line: {line!r}")
        name, value = line.split(":", 1)
        headers.append((_canonical_name(name), value.strip()))

    # Trim body to Content-Length if specified and valid
    for name, value in headers:
        if name.lower() == "content-length":
            try:
                cl = int(value)
                if 0 <= cl <= len(body):
                    body = body[:cl]
            except ValueError:
                pass
            break

    if start_line.upper().startswith("SIP/"):
        parts = start_line.split(" ", 2)
        if len(parts) < 2:
            raise ValueError(f"Malformed SIP status line: {start_line!r}")
        version = parts[0]
        try:
            status_code = int(parts[1])
        except ValueError as exc:
            raise ValueError(f"Invalid SIP status code in: {start_line!r}") from exc
        reason = parts[2] if len(parts) > 2 else ""
        return SIPMessage(
            is_request=False,
            status_code=status_code,
            reason=reason,
            version=version,
            headers=headers,
            body=body,
        )

    parts = start_line.split(" ")
    if len(parts) != 3 or not parts[2].upper().startswith("SIP/"):
        raise ValueError(f"Malformed SIP request line: {start_line!r}")

    return SIPMessage(
        is_request=True,
        method=parts[0].upper(),
        uri=parts[1],
        version=parts[2],
        headers=headers,
        body=body,
    )


def serialize_sip_message(msg: SIPMessage) -> bytes:
    """Serialize a SIPMessage into RFC 3261 wire format."""
    if msg.is_request:
        start_line = f"{msg.method} {msg.uri} {msg.version}"
    else:
        start_line = f"{msg.version} {msg.status_code} {msg.reason}"

    lines = [start_line]
    has_content_length = False
    for name, value in msg.headers:
        if _canonical_name(name).lower() == "content-length":
            lines.append(f"Content-Length: {len(msg.body)}")
            has_content_length = True
        else:
            lines.append(f"{name}: {value}")

    if not has_content_length:
        lines.append(f"Content-Length: {len(msg.body)}")

    head = "\r\n".join(lines).encode("utf-8") + b"\r\n\r\n"
    return head + msg.body


def _ensure_to_tag(to_value: str, to_tag: str | None) -> str:
    if not to_tag:
        return to_value
    if ";tag=" in to_value.lower():
        return to_value
    return f"{to_value};tag={to_tag}"


def build_response(
    request: SIPMessage,
    status_code: int,
    reason: str,
    *,
    to_tag: str | None = None,
    contact: str | None = None,
    content_type: str | None = None,
    body: bytes = b"",
    extra_headers: list[tuple[str, str]] | None = None,
) -> SIPMessage:
    """Build a SIP response mirroring transaction headers from a request."""
    headers: list[tuple[str, str]] = []
    for via in request.via_headers:
        headers.append(("Via", via))
    if request.from_header:
        headers.append(("From", request.from_header))
    if request.to_header:
        headers.append(("To", _ensure_to_tag(request.to_header, to_tag)))
    if request.call_id:
        headers.append(("Call-ID", request.call_id))
    if request.cseq:
        headers.append(("CSeq", request.cseq))
    if contact:
        headers.append(("Contact", contact))
    headers.append(("User-Agent", "sip-to-ai/0.1"))
    if extra_headers:
        headers.extend(extra_headers)
    if body and content_type:
        headers.append(("Content-Type", content_type))
    headers.append(("Content-Length", str(len(body))))

    return SIPMessage(
        is_request=False,
        status_code=status_code,
        reason=reason,
        version=request.version or "SIP/2.0",
        headers=headers,
        body=body,
    )

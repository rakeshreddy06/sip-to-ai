"""Minimal SDP parser and answer builder for PCMU/8000 (20 ms ptime)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class SDPMediaOffer:
    """Parsed audio media attributes from an incoming SDP offer."""

    remote_ip: str
    remote_port: int
    payload_types: list[int] = field(default_factory=list)
    ptime: int = 20
    has_pcmu: bool = False
    telephone_event_pt: int | None = None


def parse_sdp(sdp_data: bytes | str) -> SDPMediaOffer:
    """Parse an SDP offer and extract the audio connection/codec parameters."""
    text = sdp_data.decode("utf-8", errors="replace") if isinstance(sdp_data, bytes) else sdp_data

    session_ip = ""
    audio_ip = ""
    audio_port = 0
    payload_types: list[int] = []
    ptime = 20
    in_audio = False
    has_pcmu = False
    telephone_event_pt: int | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "=" not in line:
            continue
        key, val = line.split("=", 1)

        if key == "c":
            # c=IN IP4 192.168.1.10 (optional /ttl)
            parts = val.split()
            if len(parts) >= 3:
                ip = parts[2].split("/")[0]
                if in_audio:
                    audio_ip = ip
                else:
                    session_ip = ip

        elif key == "m":
            parts = val.split()
            if parts and parts[0].lower() == "audio":
                in_audio = True
                if len(parts) >= 2:
                    audio_port = int(parts[1])
                payload_types = []
                for token in parts[3:]:
                    try:
                        payload_types.append(int(token))
                    except ValueError:
                        continue
                if 0 in payload_types:
                    has_pcmu = True
            else:
                in_audio = False

        elif key == "a" and in_audio:
            if val.lower().startswith("rtpmap:"):
                # a=rtpmap:0 PCMU/8000
                rtpmap_body = val[7:].strip()
                parts = rtpmap_body.split()
                if len(parts) >= 2:
                    try:
                        pt = int(parts[0])
                    except ValueError:
                        continue
                    codec_spec = parts[1].lower()
                    if codec_spec.startswith("pcmu/8000"):
                        has_pcmu = True
                    elif codec_spec.startswith("telephone-event/8000"):
                        telephone_event_pt = pt
            elif val.lower().startswith("ptime:"):
                try:
                    ptime = int(val[6:].strip())
                except ValueError:
                    pass

    remote_ip = audio_ip or session_ip
    if not remote_ip or audio_port <= 0:
        raise ValueError("SDP offer is missing a valid audio IP or port")

    return SDPMediaOffer(
        remote_ip=remote_ip,
        remote_port=audio_port,
        payload_types=payload_types,
        ptime=ptime,
        has_pcmu=has_pcmu,
        telephone_event_pt=telephone_event_pt,
    )


def build_sdp_answer(
    advertise_ip: str,
    rtp_port: int,
    *,
    session_id: int | None = None,
    ptime: int = 20,
    telephone_event_pt: int | None = None,
) -> bytes:
    """Build an SDP answer accepting PCMU/8000 with 20 ms packetization."""
    sid = int(time.time()) if session_id is None else session_id
    fmts = ["0"]
    if telephone_event_pt is not None:
        fmts.append(str(telephone_event_pt))

    lines = [
        "v=0",
        f"o=sip-to-ai {sid} {sid} IN IP4 {advertise_ip}",
        "s=sip-to-ai",
        f"c=IN IP4 {advertise_ip}",
        "t=0 0",
        f"m=audio {rtp_port} RTP/AVP {' '.join(fmts)}",
        "a=rtpmap:0 PCMU/8000",
    ]
    if telephone_event_pt is not None:
        lines.append(f"a=rtpmap:{telephone_event_pt} telephone-event/8000")
        lines.append(f"a=fmtp:{telephone_event_pt} 0-16")
    lines.extend(
        [
            f"a=ptime:{ptime}",
            "a=sendrecv",
        ]
    )
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")

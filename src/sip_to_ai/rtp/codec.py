"""Pure-Python G.711 mu-law codec and PCM16 resampler (Python 3.11-3.14, no audioop)."""

from __future__ import annotations

import array
import sys

ULAW_BIAS = 0x84  # 132
ULAW_CLIP = 32635
ULAW_SILENCE = 0xFF

_NEED_BYTESWAP = sys.byteorder != "little"


def _linear_to_ulaw_sample(sample: int) -> int:
    sign = 0x80 if sample < 0 else 0
    if sample < 0:
        sample = -sample
    sample = min(sample, ULAW_CLIP)
    sample += ULAW_BIAS

    # Exponent is 0..7 based on the highest set bit above bit 7
    exp = sample.bit_length() - 8
    if exp < 0:
        exp = 0
    elif exp > 7:
        exp = 7

    mantissa = (sample >> (exp + 3)) & 0x0F
    return (~(sign | (exp << 4) | mantissa)) & 0xFF


def _ulaw_to_linear_sample(ulaw_byte: int) -> int:
    u = (~ulaw_byte) & 0xFF
    sign = u & 0x80
    exp = (u >> 4) & 0x07
    mantissa = u & 0x0F
    sample = ((mantissa << 3) + ULAW_BIAS) << exp
    sample -= ULAW_BIAS
    return -sample if sign else sample


# Precomputed lookup tables for fast pure-Python conversion
_ULAW_DECODE_TABLE: tuple[int, ...] = tuple(_ulaw_to_linear_sample(i) for i in range(256))
_PCM16_ENCODE_TABLE: bytes = bytes(
    _linear_to_ulaw_sample(i - 65536 if i >= 32768 else i) for i in range(65536)
)


def _bytes_to_pcm16_array(pcm_bytes: bytes) -> array.array:
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable])
    if _NEED_BYTESWAP:
        samples.byteswap()
    return samples


def _pcm16_array_to_bytes(samples: array.array) -> bytes:
    if _NEED_BYTESWAP:
        swapped = array.array("h", samples)
        swapped.byteswap()
        return swapped.tobytes()
    return samples.tobytes()


def ulaw_to_pcm16(ulaw_bytes: bytes) -> bytes:
    """Decode G.711 mu-law bytes into signed 16-bit little-endian linear PCM."""
    if not ulaw_bytes:
        return b""
    table = _ULAW_DECODE_TABLE
    samples = array.array("h", (table[b] for b in ulaw_bytes))
    return _pcm16_array_to_bytes(samples)


def pcm16_to_ulaw(pcm_bytes: bytes) -> bytes:
    """Encode signed 16-bit little-endian linear PCM into G.711 mu-law bytes."""
    if not pcm_bytes:
        return b""
    samples = _bytes_to_pcm16_array(pcm_bytes)
    table = _PCM16_ENCODE_TABLE
    return bytes(table[s & 0xFFFF] for s in samples)


def resample_pcm16(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Resample mono signed 16-bit little-endian PCM between sample rates.

    Optimized for telephony <-> AI rates (8kHz <-> 16kHz and 24kHz <-> 8kHz),
    with anti-aliasing boxcar averaging when downsampling by an integer factor.
    """
    if src_rate <= 0 or dst_rate <= 0:
        raise ValueError(f"Invalid sample rates: src_rate={src_rate}, dst_rate={dst_rate}")
    if src_rate == dst_rate or not pcm_bytes:
        return pcm_bytes

    src = _bytes_to_pcm16_array(pcm_bytes)
    n_src = len(src)
    if n_src == 0:
        return b""

    # Fast integer downsampling with boxcar low-pass averaging (e.g. 24kHz -> 8kHz, 16kHz -> 8kHz)
    if src_rate > dst_rate and src_rate % dst_rate == 0:
        factor = src_rate // dst_rate
        n_dst = n_src // factor
        out = array.array("h", [0]) * n_dst
        if factor == 3:
            for i in range(n_dst):
                base = i * 3
                out[i] = (src[base] + src[base + 1] + src[base + 2]) // 3
        elif factor == 2:
            for i in range(n_dst):
                base = i * 2
                out[i] = (src[base] + src[base + 1]) >> 1
        else:
            for i in range(n_dst):
                base = i * factor
                total = 0
                for j in range(factor):
                    total += src[base + j]
                out[i] = total // factor
        return _pcm16_array_to_bytes(out)

    # Fast integer upsampling with linear interpolation (e.g. 8kHz -> 16kHz, 8kHz -> 24kHz)
    if dst_rate > src_rate and dst_rate % src_rate == 0:
        factor = dst_rate // src_rate
        out = array.array("h", [0]) * (n_src * factor)
        if factor == 2:
            for i in range(n_src - 1):
                s0 = src[i]
                s1 = src[i + 1]
                base = i * 2
                out[base] = s0
                out[base + 1] = (s0 + s1) >> 1
            last = src[n_src - 1]
            out[(n_src - 1) * 2] = last
            out[(n_src - 1) * 2 + 1] = last
        elif factor == 3:
            for i in range(n_src - 1):
                s0 = src[i]
                s1 = src[i + 1]
                base = i * 3
                out[base] = s0
                out[base + 1] = (2 * s0 + s1) // 3
                out[base + 2] = (s0 + 2 * s1) // 3
            last = src[n_src - 1]
            base = (n_src - 1) * 3
            out[base] = last
            out[base + 1] = last
            out[base + 2] = last
        else:
            for i in range(n_src - 1):
                s0 = src[i]
                diff = src[i + 1] - s0
                base = i * factor
                for j in range(factor):
                    out[base + j] = s0 + (diff * j) // factor
            last = src[n_src - 1]
            base = (n_src - 1) * factor
            for j in range(factor):
                out[base + j] = last
        return _pcm16_array_to_bytes(out)

    # General linear interpolation fallback
    n_dst = max(1, round(n_src * dst_rate / src_rate))
    out = array.array("h", [0]) * n_dst
    ratio = src_rate / dst_rate
    max_idx = n_src - 1
    for i in range(n_dst):
        pos = i * ratio
        idx = int(pos)
        if idx >= max_idx:
            out[i] = src[max_idx]
        else:
            frac = pos - idx
            s0 = src[idx]
            s1 = src[idx + 1]
            val = int(round(s0 + (s1 - s0) * frac))
            if val > 32767:
                val = 32767
            elif val < -32768:
                val = -32768
            out[i] = val
    return _pcm16_array_to_bytes(out)

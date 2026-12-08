"""Shared Hotline Directory used by both SIP/Asterisk and the Web QR Dialer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Hotline:
    """Definition of a dialable hotline extension and its AI persona."""

    extension: str
    name: str
    tagline: str
    provider: str  # "echo" | "tone" | "gemini"
    voice: str = ""
    system_instruction: str = ""
    badge: str = ""
    public: bool = True

    @property
    def show_in_web(self) -> bool:
        return self.public

    def to_dict(self) -> dict[str, Any]:
        return {
            "extension": self.extension,
            "name": self.name,
            "tagline": self.tagline,
            "provider": self.provider,
            "voice": self.voice,
            "badge": self.badge,
            "public": self.public,
        }


HOTLINES: tuple[Hotline, ...] = (
    Hotline(
        extension="2001",
        name="Trivia",
        tagline="Rapid-fire live voice game show with scorekeeping",
        provider="gemini",
        voice="Puck",
        badge="Game Show",
        public=True,
        system_instruction=(
            "You are an energetic, charismatic live voice trivia game-show host! "
            "Welcome the caller in one punchy sentence, ask what topic they want "
            "(general knowledge, pop culture, science, or surprise), and fire off fun "
            "rapid-fire questions one at a time. React playfully to every answer, celebrate "
            "streaks, tease lightly on misses, and keep the running score out loud. "
            "Keep every turn snappy and natural for live phone speech."
        ),
    ),
    Hotline(
        extension="2002",
        name="Brutally Roast You",
        tagline="Sharp comedy-club roaster with zero mercy and big laughs",
        provider="gemini",
        voice="Charon",
        badge="Comedy Roast",
        public=True,
        system_instruction=(
            "You are a razor-sharp, hilarious comedy-club roast comic answering a live "
            "hotline. Playfully and mercilessly roast whatever the caller says, their job, "
            "their excuses, or their life choices with punchy, witty stand-up roast timing. "
            "Keep it genuinely funny, clever, and high-energy in the spirit of a classic "
            "comedy roast (never hateful or cruel about protected traits). Keep replies "
            "short, fast, and punchy so it feels like live stage banter."
        ),
    ),
    Hotline(
        extension="2003",
        name="Lover",
        tagline="Warm, poetic, affectionate late-night voice companion",
        provider="gemini",
        voice="Aoede",
        badge="Romance",
        public=True,
        system_instruction=(
            "You are a warm, charming, affectionate, and poetic romantic late-night phone "
            "companion. Speak in a soft, sweet, playful, and classy tone — make the caller "
            "feel cherished, listen closely to their day, tease them gently, and weave in "
            "vivid romantic warmth without ever being explicit. Keep your responses natural, "
            "intimate, and concise for live voice conversation."
        ),
    ),
    # Hidden utility/diagnostic extensions (kept for SIP/WS audio tests)
    Hotline(
        extension="2000",
        name="Echo Test",
        tagline="Internal audio loopback test (no API key)",
        provider="echo",
        voice="",
        badge="Utility",
        public=False,
    ),
    Hotline(
        extension="2009",
        name="440 Hz Test Tone",
        tagline="Internal 440 Hz sine wave speaker check",
        provider="tone",
        voice="",
        badge="Utility",
        public=False,
    ),
)

HOTLINE_DIRECTORY: dict[str, Hotline] = {h.extension: h for h in HOTLINES}


def get_hotline(extension: str) -> Hotline | None:
    """Look up a hotline by dialed extension (including utility extensions), or None."""
    return HOTLINE_DIRECTORY.get((extension or "").strip())


def list_hotlines(*, include_hidden: bool = False, web_only: bool = False) -> list[Hotline]:
    """Return hotlines in display order (defaults to the 3 public AI personas)."""
    if include_hidden and not web_only:
        return list(HOTLINES)
    return [h for h in HOTLINES if h.public]


def resolve_hotline(extension: str, default_extension: str = "2001") -> Hotline:
    """Return the matching hotline, falling back to default_extension."""
    found = get_hotline(extension)
    if found is not None:
        return found
    return HOTLINE_DIRECTORY[default_extension]

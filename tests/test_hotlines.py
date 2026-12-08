"""Unit tests for the 3-persona Hotline Directory and Web/PORT config."""

from __future__ import annotations

import pytest

from sip_to_ai.ai import EchoProvider, GeminiLiveProvider, ToneProvider
from sip_to_ai.config import Config
from sip_to_ai.features.hotlines import (
    HOTLINE_DIRECTORY,
    get_hotline,
    list_hotlines,
    resolve_hotline,
)
from sip_to_ai.session import create_provider_for_extension, resolve_extension_persona


def test_hotline_directory_has_only_three_public_personas():
    public = list_hotlines()
    assert [(h.extension, h.name, h.provider, h.voice) for h in public] == [
        ("2001", "Trivia", "gemini", "Puck"),
        ("2002", "Brutally Roast You", "gemini", "Charon"),
        ("2003", "Lover", "gemini", "Aoede"),
    ]

    # Old personas removed
    assert get_hotline("2004") is None
    assert get_hotline("2005") is None

    # Utility extensions remain in internal lookup but hidden from public lists
    echo = get_hotline("2000")
    tone = get_hotline("2009")
    assert echo is not None and echo.provider == "echo" and echo.public is False
    assert tone is not None and tone.provider == "tone" and tone.public is False
    assert set(HOTLINE_DIRECTORY) == {"2000", "2001", "2002", "2003", "2009"}
    assert len(list_hotlines(include_hidden=True)) == 5
    assert resolve_hotline("9999").extension == "2001"


def test_session_routes_three_personas_with_matching_voice_and_prompt():
    cfg = Config.from_env({"AI_PROVIDER": "gemini", "GEMINI_API_KEY": "test-key"})

    assert isinstance(create_provider_for_extension("2000", cfg), EchoProvider)
    assert isinstance(create_provider_for_extension("2009", cfg), ToneProvider)

    trivia = create_provider_for_extension("2001", cfg)
    assert isinstance(trivia, GeminiLiveProvider)
    assert trivia.voice == "Puck"
    assert "trivia" in trivia.system_instruction.lower()

    roast = create_provider_for_extension("2002", cfg)
    assert isinstance(roast, GeminiLiveProvider)
    assert roast.voice == "Charon"
    assert "roast" in roast.system_instruction.lower()

    lover = create_provider_for_extension("2003", cfg)
    assert isinstance(lover, GeminiLiveProvider)
    assert lover.voice == "Aoede"
    assert "romantic" in lover.system_instruction.lower()

    hotline, voice, prompt = resolve_extension_persona("2002", cfg)
    assert hotline.name == "Brutally Roast You"
    assert voice == "Charon"
    assert "roast" in prompt.lower()


def test_web_config_env_vars_and_port_fallback():
    defaults = Config.from_env({})
    assert defaults.web_enabled is True
    assert defaults.web_host == "0.0.0.0"
    assert defaults.web_port == 8080

    # PORT env var honored when WEB_PORT is unset
    from_port = Config.from_env({"PORT": "9001"})
    assert from_port.web_port == 9001

    # Explicit WEB_PORT takes precedence over PORT
    both = Config.from_env({"PORT": "9001", "WEB_PORT": "9090"})
    assert both.web_port == 9090

    custom = Config.from_env(
        {
            "WEB_ENABLED": "false",
            "WEB_HOST": "127.0.0.1",
            "WEB_PORT": "9090",
            "WEB_PUBLIC_URL": "https://call.example.com/",
            "WEB_ACCESS_TOKEN": "s3cr3t",
            "WEB_MAX_CONCURRENT_CALLS": "4",
            "WEB_MAX_CALL_SECONDS": "120",
        }
    )
    assert custom.web_enabled is False
    assert custom.web_host == "127.0.0.1"
    assert custom.web_port == 9090
    assert custom.web_public_url == "https://call.example.com"
    assert custom.web_access_token == "s3cr3t"
    assert custom.web_max_concurrent_calls == 4
    assert custom.web_max_call_seconds == 120

    with pytest.raises(ValueError):
        Config.from_env({"WEB_MAX_CONCURRENT_CALLS": "0"})

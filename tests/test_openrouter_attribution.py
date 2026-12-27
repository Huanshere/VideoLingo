"""Unit tests for OpenRouter attribution headers and opt-in OpenRouter TTS preset."""

import io
import sys
import wave
from types import SimpleNamespace

import pytest

from core.tts_backend import openai_tts
from core.utils.openrouter import (
    OPENROUTER_BASE_URL,
    OPENROUTER_HEADERS,
    is_openrouter_url,
    openrouter_headers,
)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://openrouter.ai/api/v1", True),
        ("https://openrouter.ai/api/v1/audio/speech", True),
        ("https://api.openrouter.ai/v1", True),
        ("https://api.openlux.ai/v1", False),
        ("https://openrouter.ai.evil.test/v1", False),
        ("http://localhost:8880/v1", False),
        ("", False),
    ],
)
def test_is_openrouter_url_checks_hostname(url, expected):
    assert is_openrouter_url(url) is expected
    assert openrouter_headers(url) == (OPENROUTER_HEADERS if expected else {})


def test_openai_tts_defaults_remain_untouched(monkeypatch, tmp_path):
    class Audio:
        status_code = 200
        content = b"RIFF"

    calls = []
    monkeypatch.setattr(openai_tts, "load_key", lambda key: "alloy" if key.endswith("voice") else "lux-key")
    monkeypatch.setattr(openai_tts, "load_key_or", lambda key, default: default)
    monkeypatch.setattr(
        openai_tts.requests,
        "post",
        lambda url, **kwargs: calls.append((url, kwargs["headers"], kwargs["json"])) or Audio(),
    )

    out = tmp_path / "default.wav"
    openai_tts.openai_tts("Hello", str(out))

    assert len(calls) == 1
    url, headers, body = calls[0]
    assert url == "https://api.openlux.ai/v1/audio/speech"
    assert body["model"] == "gpt-4o-mini-tts"
    assert body["voice"] == "alloy"
    assert headers == {"Authorization": "Bearer lux-key"}
    assert out.read_bytes() == b"RIFF"


def test_openai_tts_openrouter_provider_preset_and_headers(monkeypatch, tmp_path):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x01\x00")

    class Audio:
        status_code = 200
        content = buffer.getvalue()

    calls = []
    config = {
        "openai_tts.provider": "openrouter",
        "openai_tts.openrouter_api_key": "sk-or-test",
        "openai_tts.base_url": "https://stale.example/v1",
        "openai_tts.model": "unrelated-model",
    }
    monkeypatch.setattr(openai_tts, "load_key", lambda key: "alloy" if key.endswith("voice") else "sk-or-test")
    monkeypatch.setattr(openai_tts, "load_key_or", lambda key, default: config.get(key, default))
    monkeypatch.setattr(
        openai_tts.requests,
        "post",
        lambda url, **kwargs: calls.append((url, kwargs["headers"], kwargs["json"], kwargs["allow_redirects"])) or Audio(),
    )

    out = tmp_path / "openrouter.wav"
    openai_tts.openai_tts("Hello", str(out))

    assert len(calls) == 1
    url, headers, body, redirects = calls[0]
    assert redirects is False
    assert url == f"{OPENROUTER_BASE_URL}/audio/speech"
    assert body["model"] == openai_tts.OPENROUTER_MODEL
    assert body["voice"] == openai_tts.OPENROUTER_VOICE
    assert body["response_format"] == "wav"
    assert headers == {"Authorization": "Bearer sk-or-test", **OPENROUTER_HEADERS}
    with wave.open(str(out), "rb") as audio:
        assert audio.getframerate() == 24000
        assert audio.readframes(1) == b"\x01\x00"

    invalid = tmp_path / "invalid.wav"
    Audio.content = b"not audio"
    with pytest.raises(ValueError, match="invalid WAV"):
        openai_tts.openai_tts.__wrapped__("Hello", str(invalid))
    assert not invalid.exists()


@pytest.mark.parametrize("provider,base_url,router_key,voice", [
    ("openrouter", "https://api.openlux.ai/v1", "", "Kore"),
    ("openrouter", "https://example.test/v1", "router-key", "alloy"),
    ("openlux", "https://openrouter.ai/api/v1", "router-key", "Kore"),
    ("typo", "https://api.openlux.ai/v1", "router-key", "Kore"),
])
def test_openai_tts_invalid_configuration_fails_before_request(monkeypatch, provider, base_url, router_key, voice):
    config = {"openai_tts.provider": provider, "openai_tts.base_url": base_url,
              "openai_tts.openrouter_api_key": router_key, "openai_tts.openrouter_voice": voice}
    monkeypatch.setattr(openai_tts, "load_key", lambda key: "lux-secret")
    monkeypatch.setattr(openai_tts, "load_key_or", lambda key, default: config.get(key, default))
    with pytest.raises(ValueError):
        openai_tts.resolve_request_config()


def test_openai_tts_provider_credentials_are_independent(monkeypatch):
    config = {"openai_tts.provider": "openrouter", "openai_tts.openrouter_api_key": "router-secret",
              "openai_tts.base_url": "https://custom.example/v1", "openai_tts.model": "custom-model"}
    monkeypatch.setattr(openai_tts, "load_key", lambda key: {"openai_tts.api_key": "lux-secret", "openai_tts.voice": "nova"}[key])
    monkeypatch.setattr(openai_tts, "load_key_or", lambda key, default: config.get(key, default))
    url, model, voice, headers = openai_tts.resolve_request_config()
    assert (url, model, voice, headers["Authorization"]) == (OPENROUTER_BASE_URL, openai_tts.OPENROUTER_MODEL, "Kore", "Bearer router-secret")
    config["openai_tts.provider"] = "openlux"
    url, model, voice, headers = openai_tts.resolve_request_config()
    assert (url, model, voice, headers["Authorization"]) == ("https://custom.example/v1", "custom-model", "nova", "Bearer lux-secret")


def test_ask_gpt_adds_openrouter_headers_only_for_openrouter_base_url(monkeypatch, tmp_path):
    import core.utils  # noqa: F401
    ask_gpt_module = sys.modules["core.utils.ask_gpt"]

    seen = []

    class FakeCompletions:
        def create(self, **kwargs):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])

    def fake_openai(**kwargs):
        seen.append(kwargs)
        return SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))

    monkeypatch.setattr(ask_gpt_module, "OpenAI", fake_openai)
    ask_gpt_module._client.cache_clear()
    monkeypatch.setattr(ask_gpt_module, "GPT_LOG_FOLDER", str(tmp_path))

    for idx, base_url in enumerate(["https://openrouter.ai/api/v1", "https://api.example.com/v1"]):
        config = {
            "api.key": "sk-test",
            "api.base_url": base_url,
            "api.model": "openai/gpt-4o-mini",
            "api.llm_support_json": False,
        }
        monkeypatch.setattr(ask_gpt_module, "load_key", config.get)
        assert ask_gpt_module.ask_gpt(f"hello-{idx}", log_title=f"test-{idx}") == "ok"

    assert seen[0]["default_headers"] == OPENROUTER_HEADERS
    assert "default_headers" not in seen[1]

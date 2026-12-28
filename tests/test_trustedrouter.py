"""Unit tests for the TrustedRouter speech preset, app name header and model list."""

import io
import sys
import wave

import pytest
from streamlit.testing.v1 import AppTest

from core.tts_backend import openai_tts
from core.utils import trustedrouter
from core.utils.trustedrouter import (
    TRUSTEDROUTER_BASE_URL,
    TRUSTEDROUTER_HEADERS,
    is_trustedrouter_url,
    trustedrouter_headers,
)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://api.trustedrouter.com/v1", True),
        ("https://API.TrustedRouter.com/v1/", True),
        ("https://openrouter.ai/api/v1", False),
        ("https://trustedrouter.com.evil.test/v1", False),
        ("https://nottrustedrouter.com/v1", False),
        ("", False),
    ],
)
def test_app_name_is_sent_to_trustedrouter_only(url, expected):
    assert is_trustedrouter_url(url) is expected
    assert trustedrouter_headers(url) == (TRUSTEDROUTER_HEADERS if expected else {})


def _wav():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x01\x00")
    return buffer.getvalue()


def test_speech_preset_uses_its_own_key_and_endpoint(monkeypatch, tmp_path):
    class Audio:
        status_code = 200
        content = _wav()

    calls = []
    config = {
        "openai_tts.provider": "trustedrouter",
        "openai_tts.trustedrouter_api_key": "sk-tr-test",
        "openai_tts.openrouter_api_key": "sk-or-test",
        "openai_tts.base_url": "https://stale.example/v1",
        "openai_tts.model": "unrelated-model",
    }
    monkeypatch.setattr(openai_tts, "load_key", lambda key: "lux-secret")
    monkeypatch.setattr(openai_tts, "load_key_or", lambda key, default: config.get(key, default))
    monkeypatch.setattr(openai_tts.requests, "post", lambda url, **kwargs: calls.append((url, kwargs)) or Audio())

    out = tmp_path / "speech.wav"
    openai_tts.openai_tts("Hello", str(out))

    (url, request), = calls
    assert url == f"{TRUSTEDROUTER_BASE_URL}/audio/speech"
    assert request["headers"] == {"Authorization": "Bearer sk-tr-test", "X-Title": "VideoLingo"}
    assert request["allow_redirects"] is False
    assert request["json"] == {"model": "google/gemini-3.8-flash-tts", "input": "Hello", "voice": "Kore",
                               "response_format": "wav"}
    assert out.read_bytes() == Audio.content

    invalid = tmp_path / "invalid.wav"
    Audio.content = b"not audio"
    with pytest.raises(ValueError, match="TrustedRouter TTS returned invalid WAV"):
        openai_tts.openai_tts.__wrapped__("Hello", str(invalid))
    assert not invalid.exists()


@pytest.mark.parametrize("config", [
    {"openai_tts.provider": "trustedrouter", "openai_tts.openrouter_api_key": "sk-or-test"},
    {"openai_tts.provider": "openlux", "openai_tts.base_url": TRUSTEDROUTER_BASE_URL},
])
def test_no_other_key_is_sent_to_trustedrouter(monkeypatch, config):
    monkeypatch.setattr(openai_tts, "load_key", lambda key: "lux-secret")
    monkeypatch.setattr(openai_tts, "load_key_or", lambda key, default: config.get(key, default))
    with pytest.raises(ValueError, match="TrustedRouter"):
        openai_tts.resolve_request_config()


def test_model_list_has_text_models_and_is_read_without_the_key(monkeypatch):
    import core.utils  # noqa: F401
    ask_gpt_module = sys.modules["core.utils.ask_gpt"]

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"id": "z/model"}, {"id": "a/model", "context_length": None}, {"name": "no id"}, "text"]}

    calls = []
    config = {"api.key": "sk-tr-test", "api.base_url": "https://api.trustedrouter.com"}
    monkeypatch.setattr(ask_gpt_module, "load_key", config.get)
    monkeypatch.setattr(trustedrouter.requests, "get", lambda url, **kwargs: calls.append((url, kwargs)) or Reply())

    assert ask_gpt_module.list_models() == ["a/model", "z/model"]
    (url, request), = calls
    assert url == f"{TRUSTEDROUTER_BASE_URL}/models"
    assert request["params"] == {"output_modalities": "text", "view": "compact"}
    assert request["headers"] == TRUSTEDROUTER_HEADERS


def test_llm_client_sends_the_app_name(monkeypatch):
    import core.utils  # noqa: F401
    ask_gpt_module = sys.modules["core.utils.ask_gpt"]
    monkeypatch.setattr(ask_gpt_module, "OpenAI", lambda **kwargs: kwargs)
    ask_gpt_module._client.cache_clear()
    try:
        assert ask_gpt_module._client("sk-test", TRUSTEDROUTER_BASE_URL)["default_headers"] == TRUSTEDROUTER_HEADERS
        assert "default_headers" not in ask_gpt_module._client("sk-test", "https://api.example.com/v1")
    finally:
        ask_gpt_module._client.cache_clear()


def test_provider_switch_keeps_the_three_keys_separate(monkeypatch, tmp_path):
    from core.utils import config_utils
    from translations import translations

    config = tmp_path / "config.yaml"
    config.write_text("""tts_method: openai_tts
openai_tts:
  provider: openrouter
  openrouter_api_key: router-secret
  api_key: lux-secret
  voice: alloy
""", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(config))
    monkeypatch.setattr(translations, "translate", lambda text: text)

    def page():
        from core.st_utils.sidebar_setting import openai_tts_settings
        from core.st_utils.tts_settings import PROVIDERS, select_tts_method
        select_tts_method({method: method for methods in PROVIDERS.values() for method in methods})
        openai_tts_settings()

    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception
    assert app.selectbox[0].value == "OpenRouter"

    app.selectbox[0].select("TrustedRouter").run()
    assert not app.exception
    assert app.text_input[0].value == ""
    assert app.caption[0].value == "TrustedRouter: google/gemini-3.8-flash-tts · Kore"
    app.text_input[0].input("trusted-secret").run()
    assert not app.exception

    app.selectbox[0].select("OpenLux").run()
    assert not app.exception
    assert app.text_input[0].value == "lux-secret"
    app.selectbox[0].select("TrustedRouter").run()
    assert not app.exception
    assert app.text_input[0].value == "trusted-secret"
    saved = config_utils.load_key("openai_tts")
    assert saved["provider"] == "trustedrouter"
    assert (saved["api_key"], saved["openrouter_api_key"], saved["trustedrouter_api_key"]) == (
        "lux-secret", "router-secret", "trusted-secret")

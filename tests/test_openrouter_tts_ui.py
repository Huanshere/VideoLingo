"""Provider switching keeps OpenRouter credentials separate from OpenLux."""
from streamlit.testing.v1 import AppTest


def test_tts_provider_switch_keeps_keys_separate(monkeypatch, tmp_path):
    from core.utils import config_utils
    from translations import translations

    config = tmp_path / "config.yaml"
    config.write_text("""tts_method: openai_tts
openai_tts:
  api_key: lux-secret
  voice: alloy
  base_url: https://api.openlux.ai/v1
  model: gpt-4o-mini-tts
""", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(config))
    monkeypatch.setattr(translations, "translate", lambda text: text)

    def page():
        from core.st_utils.tts_settings import PROVIDERS, select_tts_method
        select_tts_method({method: method for methods in PROVIDERS.values() for method in methods})

    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception
    assert app.selectbox[0].value == "OpenLux"
    assert app.text_input[0].value == "lux-secret"

    app.selectbox[0].select("OpenRouter").run()
    assert not app.exception
    assert app.text_input[0].value == ""
    assert config_utils.load_key("openai_tts.provider") == "openrouter"
    assert config_utils.load_key("openai_tts.api_key") == "lux-secret"
    app.text_input[0].input("router-secret").run()
    assert not app.exception
    assert config_utils.load_key("openai_tts.openrouter_api_key") == "router-secret"

    app.selectbox[0].select("OpenLux").run()
    assert not app.exception
    assert app.text_input[0].value == "lux-secret"
    assert config_utils.load_key("openai_tts.provider") == ""
    assert config_utils.load_key("openai_tts.openrouter_api_key") == "router-secret"
    app.selectbox[0].select("OpenRouter").run()
    assert not app.exception
    assert app.text_input[0].value == "router-secret"

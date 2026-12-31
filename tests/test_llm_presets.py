"""Unit tests for optional LLM provider presets."""

import re

from core.st_utils.llm_presets import (
    CUSTOM_PRESET,
    LLM_PRESETS,
    PRESET_OPTIONS,
    apply_llm_preset,
    detect_llm_preset,
    llm_preset_label,
)


def _normalize(base_url):
    base_url = str(base_url or "").strip()
    base_url = re.sub(r"/chat/completions/?$", "", base_url.rstrip("/"))
    if "v1" not in base_url and not re.search(r"/v\d+$", base_url):
        base_url = base_url.strip("/") + "/v1"
    return base_url


def test_opendesign_go_preset_definition():
    preset = LLM_PRESETS["OpenDesign Go"]
    assert preset["base_url"] == "https://amr-link.open-design.ai/v1"
    assert preset["model"] == "deepseek-v4.1-flash"
    assert PRESET_OPTIONS[-1] == CUSTOM_PRESET


def test_detect_llm_preset_matches_normalized_urls():
    assert detect_llm_preset("https://api.openlux.ai/v1", normalizer=_normalize) == "OpenLux"
    assert detect_llm_preset("https://amr-link.open-design.ai/v1", normalizer=_normalize) == "OpenDesign Go"
    assert detect_llm_preset("https://amr-link.open-design.ai", normalizer=_normalize) == "OpenDesign Go"
    assert detect_llm_preset("https://amr-link.open-design.ai/v1/chat/completions", normalizer=_normalize) == "OpenDesign Go"
    assert detect_llm_preset("https://openrouter.ai/api/v1/", normalizer=_normalize) == "OpenRouter"
    assert detect_llm_preset("http://localhost:11434/v1", normalizer=_normalize) == CUSTOM_PRESET
    assert detect_llm_preset("", normalizer=_normalize) == CUSTOM_PRESET


def test_apply_llm_preset_updates_config_keys():
    updated = {}

    def fake_update(key, value):
        updated[key] = value

    assert apply_llm_preset("OpenDesign Go", fake_update) is True
    assert updated == {
        "api.key": "",
        "api.base_url": "https://amr-link.open-design.ai/v1",
        "api.model": "deepseek-v4.1-flash",
    }

    updated.clear()
    assert apply_llm_preset("OpenRouter", fake_update) is True
    assert updated == {
        "api.key": "",
        "api.base_url": "https://openrouter.ai/api/v1",
        "api.model": "openai/gpt-6-luna",
    }

    updated.clear()
    assert apply_llm_preset(CUSTOM_PRESET, fake_update) is False
    assert updated == {}


def test_brand_preset_labels_stay_untranslated():
    for name in LLM_PRESETS:
        assert llm_preset_label(name) == name


def test_preset_does_not_overwrite_a_url_edited_by_hand(monkeypatch):
    from streamlit.testing.v1 import AppTest

    from core.utils import config_utils

    config = {"api.base_url": "https://api.openlux.ai/v1", "api.model": "gpt-6-luna"}
    monkeypatch.setattr(config_utils, "load_key_or", config.get)
    monkeypatch.setattr(config_utils, "save_settings", config.update)

    def page():
        from core.st_utils.llm_presets import select_llm_preset
        select_llm_preset()

    app = AppTest.from_function(page, default_timeout=60).run()
    assert app.selectbox[0].value == "OpenLux"

    config.update({"api.base_url": "http://localhost:11434/v1", "api.model": "my-model"})
    app.run()
    assert config == {"api.base_url": "http://localhost:11434/v1", "api.model": "my-model"}
    assert app.selectbox[0].value == CUSTOM_PRESET

    config["api.key"] = "previous"
    app.selectbox[0].select("OpenRouter").run()
    assert config == {"api.key": "", "api.base_url": "https://openrouter.ai/api/v1", "api.model": "openai/gpt-6-luna"}
    assert app.selectbox[0].value == "OpenRouter"

    app.selectbox[0].select(CUSTOM_PRESET).run()
    assert config["api.base_url"] == "https://openrouter.ai/api/v1"
    assert app.selectbox[0].value == CUSTOM_PRESET
    assert not app.exception


def test_preset_works_on_a_config_without_api_settings(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest

    from core.utils import config_utils

    config = tmp_path / "config.yaml"
    config.write_text("display_language: en\n", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(config))

    def page():
        from core.st_utils.llm_presets import select_llm_preset
        select_llm_preset()

    app = AppTest.from_function(page, default_timeout=60).run()
    assert app.selectbox[0].value == CUSTOM_PRESET
    app.selectbox[0].select("OpenRouter").run()
    assert not app.exception
    assert config_utils.load_key("api") == {
        "key": "", "base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-6-luna"}


def test_the_selector_follows_a_url_typed_in_the_sidebar(monkeypatch, tmp_path):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    from core.utils import config_utils

    config = tmp_path / "config.yaml"
    config.write_bytes((Path(__file__).resolve().parents[1] / "config.yaml").read_bytes())
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(config))
    config_utils.save_settings({"api.base_url": "https://openrouter.ai/api/v1"})

    def page():
        from core.st_utils.sidebar_setting import llm_settings
        llm_settings()

    app = AppTest.from_function(page, default_timeout=60).run()
    assert app.selectbox(key="llm_provider_preset").value == "OpenRouter"
    url = next(item for item in app.text_input if item.value == "https://openrouter.ai/api/v1")
    url.input("http://localhost:11434/v1").run()
    assert not app.exception
    assert config_utils.load_key("api.base_url") == "http://localhost:11434/v1"
    assert app.selectbox(key="llm_provider_preset").value == CUSTOM_PRESET


def test_same_service_keeps_its_key():
    settings = {"api.key": "fixture"}
    apply_llm_preset("OpenRouter", settings.__setitem__, "https://openrouter.ai/api/v1/")
    assert settings["api.key"] == "fixture"

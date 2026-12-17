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
        "api.base_url": "https://amr-link.open-design.ai/v1",
        "api.model": "deepseek-v4.1-flash",
    }

    updated.clear()
    assert apply_llm_preset("OpenRouter", fake_update) is True
    assert updated == {"api.base_url": "https://openrouter.ai/api/v1"}

    updated.clear()
    assert apply_llm_preset(CUSTOM_PRESET, fake_update) is False
    assert updated == {}


def test_brand_preset_labels_stay_untranslated():
    for name in LLM_PRESETS:
        assert llm_preset_label(name) == name

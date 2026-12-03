"""Optional LLM provider presets for the Streamlit sidebar.

Presets only prefill ``api.base_url`` (and ``api.model`` when a default model
is defined) without adding new fields to ``config.yaml`` or changing the
existing OpenLux default.
"""

CUSTOM_PRESET = "Custom"

LLM_PRESETS = {
    "OpenLux": {
        "base_url": "https://api.openlux.ai/v1",
        "model": "gpt-6-luna",
    },
    "OpenDesign Go": {
        "base_url": "https://amr-link.open-design.ai/v1",
        "model": "deepseek-v4.1-flash",
    },
    "OpenRouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "",
    },
}

PRESET_OPTIONS = [*LLM_PRESETS.keys(), CUSTOM_PRESET]


def llm_preset_label(name):
    """Display label for an LLM preset; proper nouns stay untranslated."""
    if name == CUSTOM_PRESET:
        from translations.translations import translate as t

        return t("Custom")
    return name


def detect_llm_preset(base_url, normalizer=None):
    """Return the matching preset name for a configured base URL, or Custom."""
    if not base_url:
        return CUSTOM_PRESET
    if normalizer is None:
        from core.utils.ask_gpt import normalize_base_url as normalizer
    normalized = normalizer(base_url)
    for name, preset in LLM_PRESETS.items():
        if normalized == normalizer(preset["base_url"]):
            return name
    return CUSTOM_PRESET


def apply_llm_preset(name, update_key):
    """Apply a named LLM preset to config.yaml via ``update_key``."""
    preset = LLM_PRESETS.get(name)
    if not preset:
        return False
    update_key("api.base_url", preset["base_url"])
    if preset.get("model"):
        update_key("api.model", preset["model"])
    return True


def select_llm_preset():
    """Render an optional LLM provider preset selector in the sidebar."""
    import streamlit as st
    from translations.translations import translate as t
    from core.utils.config_utils import load_key, update_key

    current = detect_llm_preset(load_key("api.base_url"))
    chosen = st.selectbox(
        t("LLM Provider"),
        options=PRESET_OPTIONS,
        index=PRESET_OPTIONS.index(current),
        format_func=llm_preset_label,
        help=t("Optional preset to fill Base URL and model"),
        key="llm_provider_preset",
    )
    if chosen != current and chosen in LLM_PRESETS:
        apply_llm_preset(chosen, update_key)
        st.session_state.pop("_model_list", None)
        st.rerun()
    return chosen

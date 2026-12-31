"""Optional LLM provider presets for the Streamlit sidebar.

Presets fill the URL and model. A switch to another service clears the old key first.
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
        "model": "openai/gpt-6-luna",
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


def apply_llm_preset(name, update_key, previous_url=None):
    """Apply a named LLM preset to config.yaml via ``update_key``."""
    preset = LLM_PRESETS.get(name)
    if not preset:
        return False
    if detect_llm_preset(previous_url) != name:
        update_key("api.key", "")
    update_key("api.base_url", preset["base_url"])
    if preset.get("model"):
        update_key("api.model", preset["model"])
    return True


def select_llm_preset():
    """Render an optional LLM provider preset selector in the sidebar."""
    import streamlit as st
    from translations.translations import translate as t
    from core.utils.config_utils import load_key_or, save_settings

    widget = "llm_provider_preset"

    def apply():
        settings = {}
        if apply_llm_preset(st.session_state[widget], settings.__setitem__, load_key_or("api.base_url", "")):
            save_settings(settings)  # together: the old key never meets the new URL

    # A preset is applied only when it is picked. If the URL was edited by hand since,
    # the selector follows the URL instead of writing the old preset back.
    current = detect_llm_preset(load_key_or("api.base_url", ""))
    if st.session_state.get(widget) not in (current, CUSTOM_PRESET):
        st.session_state[widget] = current
    return st.selectbox(
        t("LLM Provider"),
        options=PRESET_OPTIONS,
        format_func=llm_preset_label,
        help=t("Optional preset to fill Base URL and model"),
        key=widget,
        on_change=apply,
    )

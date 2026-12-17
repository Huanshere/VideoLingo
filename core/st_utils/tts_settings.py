"""Provider grouping without changing existing TTS method/config identifiers."""

PROVIDERS = {
    "OpenLux": ("openai_tts",),
    "OpenRouter": ("openai_tts",),
    "302.ai": ("f5tts",),
    "SiliconFlow": ("sf_fish_tts", "sf_cosyvoice2"),
    "Fish Audio": ("fish_audio",),
    "ModelBest": ("voxcpm",),
    "Microsoft Edge": ("edge_tts",),
    "Local service": ("gpt_sovits",),
    "Custom provider": ("custom_tts",),
}
KEY_PATHS = {
    "OpenLux": ("openai_tts.api_key",),
    "OpenRouter": ("openai_tts.openrouter_api_key",),
    "302.ai": ("f5tts.302_api",),
    "SiliconFlow": ("sf_fish_tts.api_key", "sf_cosyvoice2.api_key"),
    "Fish Audio": ("fish_audio.api_key",),
}

# ------------
# Provider labels
# ------------
# These names are UI copy and have an entry in every translations/*.json.
# Every other provider name is a company or product name. The dropdown shows it
# as written. It is not a translation key: translate() would warn, then return
# the same text.
TRANSLATED_PROVIDERS = {"Local service", "Custom provider"}


def provider_label(name):
    """Label of one TTS provider in the current display language."""
    if name not in TRANSLATED_PROVIDERS:
        return name
    from translations.translations import translate as t
    return t(name)


def configured_keys(provider, method, load_key):
    """Prefer the selected method; reuse a sole existing key without writing it."""
    paths = KEY_PATHS[provider]
    values = {path: str(load_key(path) or "") for path in paths}  # YAML reads a digits-only key as int
    usable = {path: value for path, value in values.items()
              if value and not value.startswith("YOUR_")}
    current = paths[PROVIDERS[provider].index(method)]
    conflict = len(set(usable.values())) > 1
    value = usable.get(current, "" if conflict else next(iter(usable.values()), ""))
    return value, conflict


def save_settings(values):
    """Write `section.key` values; a section that an older config.yaml does not have is created."""
    from core.utils import config_utils

    with config_utils.lock:
        with open(config_utils.CONFIG_PATH, encoding="utf-8") as file:
            data = config_utils.yaml.load(file)
        for path, value in values.items():
            if "." not in path:
                data[path] = value
                continue
            section, key = path.split(".")
            if not isinstance(data.get(section), dict):
                data[section] = {}
            data[section][key] = value
        with open(config_utils.CONFIG_PATH, "w", encoding="utf-8") as file:
            config_utils.yaml.dump(data, file)


def save_provider_key(provider, value):
    """Update legacy fields together; never migrate credentials on page render."""
    save_settings({path: value for path in KEY_PATHS[provider]})


def select_tts_method(labels):
    import streamlit as st
    from translations.translations import translate as t
    from core.utils.config_utils import load_key, load_key_or, update_key

    current = load_key("tts_method")
    provider = next((name for name, methods in PROVIDERS.items() if current in methods), None)
    if current == "openai_tts":
        provider = "OpenRouter" if str(load_key_or("openai_tts.provider", "")).strip().lower() == "openrouter" else "OpenLux"
    chosen = st.selectbox(t("TTS Provider"), list(PROVIDERS),
                          index=list(PROVIDERS).index(provider) if provider else None,
                          format_func=provider_label)
    if chosen is None:
        st.warning(t("The dubbing method of your configuration is not available any more. Select another one."))
        return None
    methods = PROVIDERS[chosen]
    if len(methods) == 1:  # nothing to choose: no box
        selected = methods[0]
    else:
        # After a provider switch the old method is not in the list: take the provider's first one
        selected = st.selectbox(t("TTS Method"), methods,
                                index=methods.index(current) if current in methods else 0,
                                format_func=lambda method: labels[method])
    if selected is None:
        return None
    if chosen in ("OpenLux", "OpenRouter"):
        active = "OpenRouter" if str(load_key_or("openai_tts.provider", "")).strip().lower() == "openrouter" else "OpenLux"
        if chosen != active:
            save_settings({"tts_method": "openai_tts",
                           "openai_tts.provider": "openrouter" if chosen == "OpenRouter" else ""})
            st.rerun()
    if selected != current:
        update_key("tts_method", selected)
        st.rerun()
    if chosen in KEY_PATHS:
        load_optional = lambda path: load_key_or(path, "")  # a provider that is newer than the config.yaml
        value, conflict = configured_keys(chosen, selected, load_optional)
        if conflict:
            st.warning(t("Existing methods use different keys. Editing this field replaces all keys for this provider."))
        label = t("OpenRouter API key") if chosen == "OpenRouter" else t("Provider API Key")
        help_text = None if chosen == "OpenRouter" else t("Shared by all TTS methods under this provider.")
        entered = st.text_input(label, value=value, type="password", key=f"tts_key_{chosen}",
                                help=help_text)
        if entered != value:
            save_provider_key(chosen, entered)
            st.rerun()
        # A sole legacy key is shown for convenience, but only saving propagates it.
        if value and any(load_optional(p) != value for p in KEY_PATHS[chosen]):
            if st.button(t("Use this key for all methods"), key=f"tts_share_{chosen}"):
                save_provider_key(chosen, value)
                st.rerun()
    return selected

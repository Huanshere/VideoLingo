import importlib.util
import time
import streamlit as st
import requests
from translations.translations import translate as t
from core._1_ytdlp import is_audio_only_input
from core.st_utils.config_widgets import config_input, config_select, config_toggle
from core.st_utils.tts_settings import is_openrouter_tts, select_tts_method
from core.utils import *
from core.utils.ask_gpt import is_local_endpoint, normalize_base_url
from core.utils.config_utils import save_settings


def burned_subtitles_settings():
    """Which subtitles are burned into the subtitle video and into the dubbed video."""
    from core.utils.subtitle_style import BURN_MODE_KEYS
    labels = {"bilingual": t("Bilingual"), "translation": t("Translation only"), "source": t("Source only")}
    columns = st.columns(2)
    for column, video, label in zip(columns, ("subtitle", "dubbed"), (t("Subtitle video"), t("Dubbed video"))):
        key, default = BURN_MODE_KEYS[video]
        with column:
            config_select(label, key, labels, default=default, key=f"burn_mode_{video}",
                          help=t("Which subtitles are burned into this video"))


def subtitle_style_settings():
    """Font, size and color of the burned-in subtitles; the other values of subtitle.style are edited in config.yaml."""
    from core.utils.subtitle_style import get_subtitle_style, save_subtitle_style, to_ass_color, to_hex_color
    with st.popover(t("Subtitle Style"), use_container_width=True):
        style = {}
        columns = st.columns(2)
        for column, kind, label in zip(columns, ("source", "translation"), (t("Source subtitles"), t("Translated subtitles"))):
            current = get_subtitle_style(kind)
            with column:
                st.markdown(f"**{label}**")
                font_name = st.text_input(
                    t("Font"), value=current["font_name"], placeholder=t("Built-in typesetting"), key=f"subtitle_font_{kind}",
                    help=t("Name of a font installed on this computer, empty for the built-in typesetting of each language"))
                font_size = st.number_input(
                    t("Font size"), min_value=1, max_value=100, value=int(current["font_size"]), key=f"subtitle_size_{kind}")
                color = st.color_picker(t("Font color"), value=to_hex_color(current["font_color"]), key=f"subtitle_color_{kind}")
            # The transparency of the configured color is kept as long as the color is
            font_color = current["font_color"] if color == to_hex_color(current["font_color"]) else to_ass_color(color)
            style[kind] = {**current, "font_name": font_name.strip(), "font_size": font_size, "font_color": font_color}
        if style != {kind: get_subtitle_style(kind) for kind in style}:
            save_subtitle_style(style)
            st.rerun()


# The languages shown first keep the order of the old dropdown
LANGUAGE_LABELS = {
    "en": "🇺🇸 English", "zh": "🇨🇳 简体中文", "es": "🇪🇸 Español", "ru": "🇷🇺 Русский",
    "fr": "🇫🇷 Français", "de": "🇩🇪 Deutsch", "it": "🇮🇹 Italiano", "ja": "🇯🇵 日本語",
    "yue": "🇭🇰 粵語", "ko": "🇰🇷 한국어", "pt": "🇵🇹 Português", "ar": "🇸🇦 العربية",
    "id": "🇮🇩 Bahasa Indonesia", "th": "🇹🇭 ไทย", "vi": "🇻🇳 Tiếng Việt", "tr": "🇹🇷 Türkçe",
    "hi": "🇮🇳 हिन्दी", "ms": "🇲🇾 Bahasa Melayu", "nl": "🇳🇱 Nederlands", "sv": "🇸🇪 Svenska",
    "da": "🇩🇰 Dansk", "fi": "🇫🇮 Suomi", "pl": "🇵🇱 Polski", "cs": "🇨🇿 Čeština",
    "fil": "🇵🇭 Filipino", "fa": "🇮🇷 فارسی", "el": "🇬🇷 Ελληνικά", "ro": "🇷🇴 Română",
    "hu": "🇭🇺 Magyar", "mk": "🇲🇰 Македонски",
}


def recognition_languages(configured=None):
    """Label -> code for the recognition language dropdown: every Qwen3-ASR language."""
    from core.asr_backend.qwen_asr_local import ISO_TO_QWEN

    langs = {"Auto": "auto"}
    for code in [*LANGUAGE_LABELS, *ISO_TO_QWEN]:
        if code in ISO_TO_QWEN and code not in langs.values():
            langs[LANGUAGE_LABELS.get(code, ISO_TO_QWEN[code])] = code
    # A code set by hand in config.yaml (WhisperX and ElevenLabs know more languages) stays selectable
    if configured not in langs.values():
        langs[str(configured)] = configured
    return langs


def _fetch_model_list(base_url, api_key):
    """Fetch available models from OpenAI-compatible /v1/models endpoint."""
    if not base_url or (not api_key and not is_local_endpoint(base_url)):
        return []
    url = normalize_base_url(base_url) + "/models"
    try:
        resp = requests.get(
            url, headers={"Authorization": f"Bearer {api_key}"} if api_key else {}, timeout=10
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])
        return sorted([m["id"] for m in data if "id" in m])
    except Exception:
        return []


def _search_models(search_term, **kwargs):
    """Search function for st_searchbox — returns models matching the search term."""
    models = st.session_state.get("_model_list", [])
    if not search_term:
        return models
    term = search_term.lower()
    matched = [m for m in models if term in m.lower()]
    # Always include the raw input as an option so users can type custom model names
    if search_term not in matched:
        matched.insert(0, search_term)
    return matched


def model_settings():
    """The model of the LLM, searchable once the list of the provider was fetched."""
    from streamlit_searchbox import _list_to_options_js, _list_to_options_py, st_searchbox

    if st.button(t("Fetch Model List"), key="fetch_models", use_container_width=True):
        with st.spinner(t("Fetching models...")):
            models = _fetch_model_list(load_key("api.base_url"), load_key("api.key"))
        st.session_state["_model_list"] = models
        if models:
            # Update searchbox internal state directly so dropdown shows options
            if "model_searchbox" in st.session_state:
                st.session_state["model_searchbox"]["options_js"] = _list_to_options_js(models)
                st.session_state["model_searchbox"]["options_py"] = _list_to_options_py(models)
            st.toast(t("Fetched {n} models").replace("{n}", str(len(models))), icon="✅")
        else:
            st.toast(t("Failed to fetch models, please check API Key and Base URL"), icon="❌")

    current_model = load_key("api.model")
    selected = st_searchbox(
        _search_models,
        placeholder=t("Search or enter model name"),
        default=current_model or None,
        default_searchterm=current_model or "",
        default_use_searchterm=True,
        default_options=st.session_state.get("_model_list") or None,
        key="model_searchbox",
        clear_on_submit=False,
    )
    if selected and selected != current_model:
        update_key("api.model", selected)


def llm_settings():
    config_input(t("API_KEY"), "api.key", placeholder=t("Enter your API key"))
    config_input(t("BASE_URL"), "api.base_url", help=t("Openai format, will add /v1/chat/completions automatically"))
    model_settings()
    if st.button("📡 " + t("Check API"), key="api", use_container_width=True):
        with st.spinner(t("Check API") + "..."):
            is_valid, error = check_api()
        show_api_check(is_valid, error)
    config_toggle(t("LLM JSON Format Support"), "api.llm_support_json",
                  help=t("Enable if your LLM supports JSON mode output"))


def mai_settings():
    provider = config_select(t("MAI provider"), "whisper.mai_provider",
                             {"azure": "Azure Speech", "openrouter": "OpenRouter"}, default="azure")
    if provider == "openrouter":
        config_input(t("OpenRouter API key"), "whisper.mai_openrouter_api_key", type="password")
        st.caption(t("Audio is sent to OpenRouter for MAI-Transcribe-2 and may incur charges."))
        return
    speech_key = config_input(
        t("Azure Speech key"), "whisper.mai_api_key", type="password",
        help=t("Use a key from an Azure Speech resource in a region where MAI-Transcribe-2 is available."),
    )
    config_input(
        t("Azure Speech region or resource endpoint"), "whisper.mai_region",
        help=t("Enter a region such as eastus, or the HTTPS endpoint of your Azure Speech resource. Leave blank to detect the region from the key."),
    )
    if st.button(t("Detect Azure Speech region"), disabled=not speech_key):
        from core.asr_backend.mai_asr import detect_region
        with st.spinner(t("Detecting Azure Speech region...")):
            detected = detect_region(speech_key)
        if detected:
            save_settings({"whisper.mai_region": detected})
            st.rerun()
        else:
            st.warning(t("Region detection failed. Check the key or enter the resource region manually."))
    st.caption(t("MAI-Transcribe-2 is in public preview. Audio is sent to Azure Speech."))


def recognition_settings():
    runtimes = {"local": t("Local"), "elevenlabs": t("ElevenLabs"), "mai": t("MAI-Transcribe-2")}
    if load_key("whisper.runtime") not in runtimes:
        st.warning(t("The 302.ai WhisperX cloud service has been retired. Select Local or ElevenLabs to continue."))
    runtime = config_select(
        t("ASR Runtime"), "whisper.runtime", runtimes,
        help=t("Local Qwen3-ASR runs best on an NVIDIA GPU or Apple Silicon (CPU works but is slow); cloud recognition requires a provider API key."),
    )
    if runtime == "local":
        backend = config_select(t("Local ASR Backend"), "whisper.backend", {
            "qwen": t("Qwen3-ASR + ForcedAligner (default)"),
            "whisperx": t("WhisperX (manual install)"),
        }, default="qwen")
        if backend == "whisperx" and importlib.util.find_spec("whisperx") is None:
            st.warning(t("WhisperX is not installed. Follow the manual page (docs/pages/docs/whisperx-manual.en-US.md) and install the extra packages yourself, or set whisper.backend to qwen."))
    elif runtime == "elevenlabs":
        config_input(t("ElevenLabs API"), "whisper.elevenlabs_api_key")
    elif runtime == "mai":
        mai_settings()


def subtitle_settings():
    source_column, target_column = st.columns(2)
    with source_column:
        languages = recognition_languages(load_key("whisper.language"))
        config_select(t("Recog Lang"), "whisper.language", {code: label for label, code in languages.items()})
    with target_column:
        config_input(t("Target Lang"), "target_language", rerun=True,
                     help=t("Input any language in natural language, as long as llm can understand"))
    recognition_settings()

    config_input(
        t("Translation style"), "translation_style", rerun=True,
        placeholder=t("e.g. colloquial, short sentences"),
        help=t("Optional. Describe the style of the translation in your own words, it is added to the translation prompt"),
    )

    demucs_available = importlib.util.find_spec("demucs") is not None
    if not demucs_available and load_key("demucs"):
        update_key("demucs", False)
    config_toggle(
        t("Vocal separation enhance"), "demucs", disabled=not demucs_available,
        help=t("Recommended for videos with loud background noise, but will increase processing time")
        if demucs_available else t("Vocal separation is unavailable in this installation"),
    )

    if is_audio_only_input():
        st.toggle(t("Burn-in Subtitles"), value=False, disabled=True,
                  help=t("Audio-only input produces subtitle files only; no video is generated."))
    elif config_toggle(t("Burn-in Subtitles"), "burn_subtitles",
                       help=t("Whether to burn subtitles into the video, will increase processing time")):
        burned_subtitles_settings()
        subtitle_style_settings()

    config_toggle(
        t("Pause before translation"), "pause_before_translate",
        help=t("Pause after the terminology is extracted, so that you can edit `output/log/terminology.json` before the translation starts"),
    )
    config_toggle(
        t("Pause after translation"), "pause_after_translate",
        help=t("Pause after the translation, so that you can edit the `Translation` column of `output/log/translation_results.xlsx` before the subtitles are generated"),
    )


def siliconflow_fish_settings():
    mode = config_select(t("Mode Selection"), "sf_fish_tts.mode", {
        "preset": t("Preset"), "custom": t("Refer_stable"), "dynamic": t("Refer_dynamic"),
    }, default="preset")
    if mode == "preset":
        config_input(t("Voice"), "sf_fish_tts.voice")


def openai_tts_settings():
    if is_openrouter_tts():
        st.caption("OpenRouter: google/gemini-2.5-flash-tts · Kore")
    else:
        config_input(t("OpenAI Voice"), "openai_tts.voice")


def fish_audio_settings():
    from core.tts_backend.fish_audio_tts import voice_id_of

    mode = config_select(t("Mode Selection"), "fish_audio.mode",
                         {"clone": t("Voice of the video"), "preset": t("Fixed voice")}, default="clone")
    if mode != "preset":
        return
    voices = dict(load_key_or("fish_audio.voices", None) or {})
    voice_id = str(load_key_or("fish_audio.voice_id", "") or "")
    other = t("Another voice of fish.audio")
    names = list(voices) + [other]
    listed = next((name for name, listed_id in voices.items() if listed_id == voice_id), other)
    # The key keeps "Another voice" selected while its field is still empty
    selected_voice = st.selectbox(t("Voice"), names, index=names.index(listed), key="fish_audio_voice")
    if selected_voice == other:
        selected_id = voice_id_of(st.text_input(
            t("Voice ID or the address of its page"), value="" if voice_id in voices.values() else voice_id,
            help=t("Open a voice on fish.audio and copy the address of its page")))
    else:
        selected_id = voices[selected_voice]
    if selected_id and selected_id != voice_id:
        save_settings({"fish_audio.voice_id": selected_id})


def gpt_sovits_settings():
    st.info(t("Please refer to Github homepage for GPT_SoVITS configuration"))
    config_input(t("SoVITS Character"), "gpt_sovits.character")
    config_select(t("Refer Mode"), "gpt_sovits.refer_mode", {
        1: t("Mode 1: Use provided reference audio only"),
        2: t("Mode 2: Use first audio from video as reference"),
        3: t("Mode 3: Use each audio from video as reference"),
    }, default=3, help=t("Configure reference audio mode for GPT-SoVITS"))


def dubbing_settings():
    method = select_tts_method({
        "openai_tts": t("OpenAI TTS"),
        "fish_audio": t("Fish Audio"),
        "sf_fish_tts": t("SiliconFlow Fish TTS"),
        "edge_tts": t("Edge TTS"),
        "gpt_sovits": t("GPT-SoVITS"),
        "custom_tts": t("Custom TTS"),
        "sf_cosyvoice2": t("SiliconFlow CosyVoice2"),
        "f5tts": t("F5-TTS"),
    })
    if method == "sf_fish_tts":
        siliconflow_fish_settings()
    elif method == "openai_tts":
        openai_tts_settings()
    elif method == "fish_audio":
        fish_audio_settings()
    elif method == "gpt_sovits":
        gpt_sovits_settings()
    elif method == "edge_tts":
        config_input(t("Edge TTS Voice"), "edge_tts.voice")


def page_setting():
    # Widen the sidebar slightly to accommodate the model searchbox
    st.markdown(
        """<style>[data-testid="stSidebar"] {min-width: 420px; max-width: 420px;}</style>""",
        unsafe_allow_html=True,
    )
    with st.expander(t("LLM Configuration"), expanded=True):
        llm_settings()
    with st.expander(t("Subtitles Settings"), expanded=True):
        subtitle_settings()
    with st.expander(t("Dubbing Settings"), expanded=True):
        dubbing_settings()


def check_api():
    """Returns (is_valid, error): one request without retries, never answered from the cache."""
    try:
        resp = ask_gpt.__wrapped__(
            f"This is a test ({time.time():.0f}), response 'message':'success' in json format.",
            resp_type="json",
            log_title="None",
        )
        if resp.get("message") == "success":
            return True, ""
        return False, f"Unexpected response: {str(resp)[:300]}"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:500]}"


def show_api_check(is_valid, error):
    if is_valid:
        st.toast(t("API Key is valid"), icon="✅")
    else:
        st.toast(t("API check failed"), icon="❌")
        st.error(f"{t('API check failed')}: {error}")

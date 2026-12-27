"""Sidebar settings of ModelBest VoxCPM: the service, the voice mode and the reference audio."""
import hashlib
import inspect

import streamlit as st

from core.st_utils.config_widgets import config_input
from core.tts_backend.voxcpm_tts import (
    DEFAULT_BASE_URL, DEFAULT_MODEL_ID, MANUAL_REFERENCE_AUDIO_PATH, MAX_REFERENCE_UPLOAD_BYTES, _resolve_mode,
    save_voxcpm_reference_audio,
)
from core.utils.config_utils import load_key, load_key_or, save_settings
from translations.translations import translate as t


def _css_text(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _inject_styles():
    browse_text = _css_text(t("Upload attachment"))
    st.markdown(
        f"""
        <style>
        .st-key-voxcpm_voice_settings {{
            border-top: 1px solid color-mix(in srgb, var(--text-color) 14%, transparent);
            margin-top: 0.75rem;
            padding-top: 0.85rem;
        }}
        .st-key-voxcpm_mode_selector [data-testid="stSegmentedControl"] {{
            width: 100%;
        }}
        .st-key-voxcpm_mode_selector [data-testid="stSegmentedControl"] button {{
            min-height: 2.5rem;
            flex: 1 1 0;
        }}
        .st-key-voxcpm_mode_selector [role="radio"][aria-checked="true"] {{
            color: var(--text-color) !important;
            background: var(--background-color) !important;
            box-shadow: inset 0 -2px 0 var(--primary-color);
        }}
        .st-key-voxcpm_reference_upload {{
            margin-top: -0.3rem;
        }}
        .st-key-voxcpm_reference_upload [data-testid="stFileUploaderDropzone"] {{
            min-height: 0 !important;
            padding: 0 !important;
            border: 0 !important;
            border-radius: 0 !important;
            background: transparent !important;
            box-shadow: none !important;
        }}
        .st-key-voxcpm_reference_upload div[data-testid="stFileUploaderDropzoneInstructions"] {{
            display: none !important;
        }}
        .st-key-voxcpm_reference_upload div[data-testid="stFileUploader"] button[kind="secondary"] {{
            width: 100%;
            min-height: 2.6rem;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 0.45rem;
            font-size: 0 !important;
        }}
        .st-key-voxcpm_reference_upload div[data-testid="stFileUploader"] button[kind="secondary"] > div {{
            display: none !important;
        }}
        .st-key-voxcpm_reference_upload div[data-testid="stFileUploader"] button[kind="secondary"]::before {{
            content: "{browse_text}";
            font-size: 0.875rem;
        }}
        .st-key-voxcpm_reference_upload div[data-testid="stFileUploader"] button[kind="secondary"]::after {{
            content: "upload";
            font-family: "Material Symbols Rounded";
            font-size: 1.05rem;
            font-weight: 400;
            line-height: 1;
        }}
        [class*="st-key-voxcpm_reference_transcript_"] {{
            margin-top: -0.35rem;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def _service_settings():
    with st.container(key="voxcpm_service_settings"):
        st.markdown(f"**{t('VoxCPM Service Settings')}**")
        config_input(t("VoxCPM API Key"), "voxcpm.api_key", type="password")
        config_input(t("VoxCPM Model ID"), "voxcpm.model_id", default=DEFAULT_MODEL_ID)
        config_input(t("VoxCPM Base URL"), "voxcpm.base_url", default=DEFAULT_BASE_URL)


def _mode_settings():
    current_mode = _resolve_mode(load_key_or("voxcpm", {}) or {})
    labels = {
        "default": t("VoxCPM Default Voice"),
        "clone": t("VoxCPM Voice Clone"),
        "high_fidelity": t("VoxCPM High-fidelity Clone"),
    }
    captions = {
        "default": t("VoxCPM Default Voice Caption"),
        "clone": t("VoxCPM Voice Clone Caption"),
        "high_fidelity": t("VoxCPM High-fidelity Clone Caption"),
    }
    with st.container(key="voxcpm_voice_settings"):
        st.markdown(f"**{t('VoxCPM Voice Settings')}**")
        mode = st.segmented_control(
            t("VoxCPM Mode"),
            options=list(labels),
            default=current_mode,
            format_func=labels.get,
            help=t("VoxCPM Mode Help"),
            width="stretch",
            key="voxcpm_mode_selector",
            label_visibility="collapsed",
        )
        if mode:
            st.caption(captions[mode])
    if mode and mode != current_mode:
        save_settings({"voxcpm.mode": mode})
        st.rerun()
    return mode


def _reference_id():
    path = MANUAL_REFERENCE_AUDIO_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def _reference_settings(mode):
    # A new version gives the uploader and the transcript a new key, which empties them.
    uploader_version = st.session_state.get("_voxcpm_reference_uploader_version", 0)
    prompt_version = st.session_state.get("_voxcpm_prompt_version", 0)
    with st.container(key="voxcpm_reference_upload"):
        uploaded_reference = st.file_uploader(
            t("VoxCPM Reference Audio"),
            type=load_key("allowed_audio_formats"),
            key=f"voxcpm_reference_audio_upload_{uploader_version}",
            help=t("VoxCPM Reference Audio Help"),
            **({"max_upload_size": MAX_REFERENCE_UPLOAD_BYTES // (1024 * 1024)}
               if "max_upload_size" in inspect.signature(st.file_uploader).parameters else {}),
        )
    if uploaded_reference is not None:
        uploaded_bytes = uploaded_reference.getvalue()
        upload_id = hashlib.sha256(uploaded_bytes).hexdigest()
        if st.session_state.get("_voxcpm_reference_upload_id") != upload_id:
            previous_reference_id = _reference_id()
            try:
                save_voxcpm_reference_audio(uploaded_bytes)
            except ValueError as exc:
                st.error(t("VoxCPM Reference Audio Error").replace("{error}", str(exc)))
            else:
                if _reference_id() != previous_reference_id:
                    save_settings({"voxcpm.prompt_text": ""})
                    prompt_version += 1
                    st.session_state["_voxcpm_prompt_version"] = prompt_version
                st.session_state["_voxcpm_reference_upload_id"] = upload_id
                st.success(t("VoxCPM Reference Audio Saved"))

    reference_path = MANUAL_REFERENCE_AUDIO_PATH
    if reference_path.exists():
        st.caption(t("VoxCPM Reference Audio Ready"))
        st.audio(str(reference_path), format="audio/wav")
        if st.button(t("Clear VoxCPM Reference Audio"), key="clear_voxcpm_reference_audio",
                     icon=":material/delete:", width="stretch"):
            reference_path.unlink(missing_ok=True)
            save_settings({"voxcpm.prompt_text": ""})
            st.session_state.pop("_voxcpm_reference_upload_id", None)
            st.session_state["_voxcpm_reference_uploader_version"] = uploader_version + 1
            st.session_state["_voxcpm_prompt_version"] = prompt_version + 1
            st.rerun()
    else:
        st.caption(t("VoxCPM Automatic Reference Audio"))

    if mode == "high_fidelity":
        current_prompt_text = load_key_or("voxcpm.prompt_text", "") or ""
        prompt_text = st.text_area(
            t("VoxCPM Reference Transcript"),
            value=current_prompt_text,
            height=96,
            placeholder=t("VoxCPM Reference Transcript Placeholder"),
            help=t("VoxCPM Reference Transcript Help"),
            key=f"voxcpm_reference_transcript_{prompt_version}",
        )
        if prompt_text != current_prompt_text:
            save_settings({"voxcpm.prompt_text": prompt_text})
        if reference_path.exists() and not prompt_text.strip():
            st.warning(t("VoxCPM Reference Transcript Required"))


def voxcpm_settings():
    _inject_styles()
    _service_settings()
    mode = _mode_settings()
    if mode != "default":
        _reference_settings(mode)

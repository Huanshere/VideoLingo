import os, sys, time

from runtime_libraries import configure_ffmpeg, configure_utf8_console
configure_utf8_console()
configure_ffmpeg(required=True)

import streamlit as st
from core._1_ytdlp import find_subtitle_file, is_audio_only_input
from core.st_utils.imports_and_utils import *
from core.task_runner import TaskRunner
from core.pipeline import get_steps, truncated_dubbing_lines
from core.utils import load_key
from core.utils.config_utils import save_settings
from core.utils.onekeycleanup import cleanup
from core.utils.delete_retry_dubbing import delete_dubbing_files
from translations.translations import DISPLAY_LANGUAGES, init_display_language, set_display_language
from core.utils.models import _TEXT_DONE_MARKER, _AUDIO_DONE_MARKER

# SET PATH
current_dir = os.path.dirname(os.path.abspath(__file__))
os.environ["PATH"] += os.pathsep + current_dir
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

st.set_page_config(page_title="VideoLingo", page_icon="docs/logo.svg")

SUB_VIDEO = "output/output_sub.mp4"
DUB_VIDEO = "output/output_dub.mp4"
DUB_AUDIO = "output/dub.mp3"


# ─── Task control UI (auto-refreshes every 1s while task is active) ───


@st.fragment(run_every=1)
def _task_control_panel(runner_key: str):
    """Renders progress bar + pause/stop buttons. Auto-refreshes every 1s."""
    runner = _get_runner(runner_key)

    if runner.state == "idle":
        return

    # Progress
    step_text = (
        f"({runner.current_step + 1}/{runner.total_steps}) {t(runner.current_label)}"
        if runner.current_step >= 0
        else ""
    )

    if runner.is_active:
        if runner.state == "paused":
            st.warning(f"⏸️ {t('Paused')} {step_text}")
            if runner.pause_message:
                st.info(t(runner.pause_message))
        else:
            st.info(f"⏳ {t('Running...')} {step_text}")
        st.progress(runner.progress)

        if runner.state == "stopping":
            st.info(t("Stopping..."))
            return

        # Control buttons
        col1, col2 = st.columns(2)
        with col1:
            paused = runner.state == "paused"
            if st.button(
                f"▶️ {t('Resume')}" if paused else f"⏸️ {t('Pause')}",
                key=f"{runner_key}_{'resume' if paused else 'pause'}",
                width="stretch",
            ):
                runner.resume() if paused else runner.pause()
                st.rerun()
        with col2:
            if st.button(
                f"⏹️ {t('Stop')}",
                key=f"{runner_key}_stop",
                width="stretch",
                type="primary",
            ):
                runner.stop()
                st.rerun()

    elif runner.state == "completed":
        st.success(t("Task completed!"))
        st.progress(1.0)
        runner.reset()
        time.sleep(0.5)
        st.rerun(scope="app")

    elif runner.state in ("stopped", "error"):
        if runner.state == "stopped":
            st.warning(f"⏹️ {t('Task stopped')} {step_text}")
        else:
            st.error(f"❌ {t('Task error')}: {runner.error_msg}")
        if st.button(t("OK"), key=f"{runner_key}_ack", width="stretch"):
            runner.reset()
            st.rerun(scope="app")


# ─── Text processing ───


def _get_runner(key):
    if key not in st.session_state:
        st.session_state[key] = TaskRunner()
    return st.session_state[key]


def _subtitle_length_controls():
    """Render inline controls for the two subtitle-length tunables.

    Both values live in config.yaml and are read by:
      - max_split_length    → core/_3_2_split_meaning.py (first pass NLP cut)
      - subtitle.max_length → core/_5_split_sub.py       (final subtitle line, by rendered width)
    """
    DEFAULT_MAX_SPLIT_LENGTH = 20
    DEFAULT_MAX_LENGTH = 80
    MAX_LENGTH_KEY = "subtitle.max_length"
    # Not shown here; a config.yaml from before the width measure has 1.2, made for counted characters
    DEFAULT_TARGET_MULTIPLIER = 1.0

    with st.expander(t("Subtitle length tuning"), expanded=False):
        st.caption(
            t(
                "These two values control how subtitles are cut. "
                "Smaller = more, shorter lines. Larger = fewer, longer lines."
            )
        )

        new_max_split = st.number_input(
            t("max_split_length (rough cut, words/tokens per chunk)"),
            min_value=8,
            max_value=60,
            value=int(load_key("max_split_length")),
            step=1,
            help=t(
                "Suggested: 18-25. Below 18 cuts too finely and hurts translation; "
                "above 25 makes downstream subtitle splitting hard to align."
            ),
            key="cfg_max_split_length",
            width=220,
        )
        new_max_length = st.number_input(
            t("max_length (width of a subtitle line, 80 = one row)"),
            min_value=20,
            max_value=200,
            value=int(load_key(MAX_LENGTH_KEY)),
            step=1,
            help=t(
                "Width as drawn: a Latin letter is about 1, a Chinese character about 2.3, "
                "80 fills one landscape row. Lower to split lines sooner, raise to keep them longer."
            ),
            key="cfg_max_length",
            width=220,
        )

        entered = {"max_split_length": int(new_max_split), MAX_LENGTH_KEY: int(new_max_length)}
        changed = any(value != load_key(key) for key, value in entered.items())
        if changed:
            save_settings(entered)

        def restore_defaults():
            save_settings({
                "max_split_length": DEFAULT_MAX_SPLIT_LENGTH,
                MAX_LENGTH_KEY: DEFAULT_MAX_LENGTH,
                "subtitle.target_multiplier": DEFAULT_TARGET_MULTIPLIER,
            })
            # Otherwise the inputs keep showing the old values and write them back on the next run
            for key in ("cfg_max_split_length", "cfg_max_length"):
                st.session_state.pop(key, None)

        st.button(
            t("Restore defaults ({split}/{length})")
            .replace("{split}", str(DEFAULT_MAX_SPLIT_LENGTH))
            .replace("{length}", str(DEFAULT_MAX_LENGTH)),
            key="restore_subtitle_length_defaults",
            on_click=restore_defaults,
        )

        if changed:
            st.rerun()


def _stage_steps(*steps):
    """The numbered list of what a stage does."""
    lines = "<br>\n".join(f"{number}. {step}" for number, step in enumerate(steps, 1))
    st.markdown(
        f"<p style='font-size: 20px;'>{t('This stage includes the following steps:')}</p>\n"
        f"<p style='font-size: 20px;'>{lines}</p>",
        unsafe_allow_html=True,
    )


def _start_button(label, key, runner, stage):
    if st.button(label, key=key):
        runner.start(get_steps(stage))
        st.rerun()


def _archive_button(key):
    if st.button(t("Archive to 'history'"), key=key):
        cleanup()
        st.rerun()


def text_processing_section():
    """Returns whether the subtitles are finished and no task is running."""
    st.header(t("b. Translate and Generate Subtitles"))
    runner = _get_runner("_text_runner")
    audio_only = is_audio_only_input()

    with st.container(border=True):
        _stage_steps(
            t("Word-level transcription and alignment"),
            t("Sentence segmentation using NLP and LLM"),
            t("Summarization and multi-step translation"),
            t("Cutting and aligning long subtitles"),
            t("Generate subtitle files") if audio_only else t("Merging subtitles into the video"),
        )
        if runner.is_active or runner.is_done:
            _task_control_panel("_text_runner")
            return False

        text_done = os.path.exists(_TEXT_DONE_MARKER) or (
            os.path.exists("output/trans.srt")
            and os.path.exists("output/src.srt")
            and (audio_only or os.path.exists(SUB_VIDEO))
        )
        if text_done:
            if not audio_only and load_key("burn_subtitles") and os.path.exists(SUB_VIDEO):
                st.video(SUB_VIDEO)
            download_subtitle_zip_button(text=t("Download All Srt Files"))
            _archive_button("cleanup_in_text_processing")
            return True

        _subtitle_length_controls()
        _start_button(t("Start Processing Subtitles"), "text_processing_button", runner, "subtitles")
        if not find_subtitle_file():
            # No `help`: its tooltip wrapper takes the button out of `button_style`
            _start_button(t("Transcribe Only"), "transcribe_only_button", runner, "transcribe")
            st.caption(t("Only generate the source subtitles `src.srt`, without translation"))
        if os.path.exists("output/src.srt"):
            st.success(t("Source subtitles are ready. You can download them, or start processing subtitles to translate them."))
            download_subtitle_zip_button(text=t("Download All Srt Files"))
        return False


# ─── Audio processing ───


def audio_processing_section():
    st.header(t("c. Dubbing"))
    runner = _get_runner("_audio_runner")

    with st.container(border=True):
        _stage_steps(
            t("Generate audio tasks and chunks"),
            t("Extract reference audio"),
            t("Generate and merge audio files"),
            t("Merge full audio"),
            t("Merge final audio into video"),
        )
        if runner.is_active or runner.is_done:
            _task_control_panel("_audio_runner")
            return
        if not (os.path.exists(_AUDIO_DONE_MARKER) or (os.path.exists(DUB_AUDIO) and os.path.exists(DUB_VIDEO))):
            _start_button(t("Start Audio Processing"), "audio_processing_button", runner, "dubbing")
            return

        st.success(t("Audio processing is complete! You can check the audio files in the `output` folder."))
        truncated = truncated_dubbing_lines()
        if truncated:
            st.warning(t("{n} dubbed line(s) did not fit their time and were cut at the end. They are listed in `output/log/dub_truncated.json`.").replace("{n}", str(len(truncated))))
        if os.path.exists(DUB_VIDEO):
            st.video(DUB_VIDEO)
        if os.path.isfile(DUB_AUDIO) and st.button(
            t("Remix and export video"), key="remix_video",
            help=t("Apply the current volume and replace the video without generating speech again."),
        ):
            from core._12_dub_to_vid import merge_video_audio
            runner.start([("Merge final audio into video", merge_video_audio)])
            st.rerun()
        if st.button(t("Delete dubbing files"), key="delete_dubbing_files"):
            delete_dubbing_files()
            st.rerun()
        _archive_button("cleanup_in_audio_processing")


# ─── Main ───


def main():
    init_display_language()
    st.set_option("client.toolbarMode", "viewer")

    logo_col, lang_col = st.columns([3, 1])
    with logo_col:
        st.image("docs/logo.png", width="stretch")
    with lang_col:
        language_values = list(DISPLAY_LANGUAGES.values())
        current_language = init_display_language()
        selected_language = st.selectbox(
            t("Display Language 🌐"),
            options=list(DISPLAY_LANGUAGES.keys()),
            index=language_values.index(current_language) if current_language in language_values else 0,
            key="display_language_selector",
        )
        new_language = DISPLAY_LANGUAGES[selected_language]
        if new_language != current_language:
            set_display_language(new_language)
            st.rerun()

    st.markdown(button_style, unsafe_allow_html=True)
    welcome_text = t(
        'Welcome to VideoLingo! 👋 You can also try it online at <a href="https://videolingo.io" target="_blank">videolingo.io</a>.'
    )
    st.markdown(
        f"<p style='font-size: 20px; color: #808080;'>{welcome_text}</p>",
        unsafe_allow_html=True,
    )
    # add settings
    with st.sidebar:
        page_setting()
        st.markdown(give_star_button(), unsafe_allow_html=True)
    if download_video_section():
        text_done = text_processing_section()
        if text_done and not is_audio_only_input():
            audio_processing_section()


if __name__ == "__main__":
    main()

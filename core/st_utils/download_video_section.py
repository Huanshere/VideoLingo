import os
import re
import shutil
from time import sleep

import streamlit as st
from core._1_ytdlp import (
    download_video_ytdlp,
    find_media_file,
    find_subtitle_file,
    get_video_info_ytdlp,
    needs_cookies,
    write_input_manifest,
)
from core._2_import_subtitles import add_input_subtitles, read_cues
from core.utils.models import _2_CLEANED_CHUNKS
from core.utils import *
from translations.translations import translate as t

OUTPUT_DIR = "output"

def _format_duration(duration):
    if duration is None:
        return "-"
    duration = int(duration)
    hours, remainder = divmod(duration, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"

def _format_upload_date(upload_date):
    if upload_date and len(str(upload_date)) == 8:
        date = str(upload_date)
        return f"{date[:4]}-{date[4:6]}-{date[6:]}"
    return upload_date or "-"

def _markdown_text(value):
    """Text of a video shown as it is, without its characters acting as Markdown."""
    return re.sub(r"([\\`*_{}\[\]()<>#+\-.!|~$:])", r"\\\1", str(value))

def _render_youtube_metadata(metadata):
    st.subheader(t("Video Information"))
    col1, col2 = st.columns([1, 2])
    with col1:
        if metadata.get("thumbnail"):
            try:
                st.image(metadata["thumbnail"])
            except Exception:
                pass
    with col2:
        st.markdown(f"**{t('Title')}**: {_markdown_text(metadata.get('title', '-'))}")
        st.markdown(f"**{t('Uploader')}**: {_markdown_text(metadata.get('uploader', metadata.get('channel', '-')))}")
        st.markdown(f"**{t('Upload Date')}**: {_format_upload_date(metadata.get('upload_date'))}")
        st.markdown(f"**{t('Duration')}**: {_format_duration(metadata.get('duration'))}")
    if metadata.get("description"):
        with st.expander(t("Description"), expanded=False):
            st.text(metadata["description"])
    tags = metadata.get("tags")
    if tags:
        tags_text = ", ".join(map(str, tags)) if isinstance(tags, (list, tuple)) else str(tags)
        st.markdown(f"**{t('Tags')}**: {_markdown_text(tags_text)}")


def _css_text(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _inject_file_uploader_i18n():
    # Streamlit does not expose official i18n for file_uploader internals.
    # Streamlit 1.49 DOM:
    #   div[data-testid="stFileUploaderDropzoneInstructions"]
    #     > span    (cloud icon, must keep)
    #     > div     (column flex)
    #         > span  (1st: "Drag and drop ... here")
    #         > span  (2nd: "Limit ... · MP4, MOV ...")
    # So we target ONLY the two direct child spans of the inner div, leaving
    # the icon and other elements untouched.
    drag_text = _css_text(t("Drag and drop file here"))
    limit_text = _css_text(t("Limit 4GB per file · MP4, MOV, AVI, MKV, FLV, WMV, WEBM, WAV, MP3, FLAC, M4A"))
    browse_text = _css_text(t("Browse files"))
    st.markdown(
        f"""
        <style>
        /* Title line */
        div[data-testid="stFileUploaderDropzoneInstructions"] > div > span:nth-of-type(1) {{
            font-size: 0 !important;
            line-height: 1.4;
        }}
        div[data-testid="stFileUploaderDropzoneInstructions"] > div > span:nth-of-type(1)::before {{
            content: "{drag_text}";
            font-size: 1rem;
        }}
        /* Sub line (limit + accepted formats) */
        div[data-testid="stFileUploaderDropzoneInstructions"] > div > span:nth-of-type(2) {{
            font-size: 0 !important;
            line-height: 1.4;
        }}
        div[data-testid="stFileUploaderDropzoneInstructions"] > div > span:nth-of-type(2)::before {{
            content: "{limit_text}";
            font-size: 0.8rem;
        }}
        /* The uploader of the subtitles takes SRT files only */
        .st-key-subtitle_upload div[data-testid="stFileUploaderDropzoneInstructions"] > div > span:nth-of-type(2)::before {{
            content: "SRT";
        }}
        /* Browse files button */
        div[data-testid="stFileUploader"] button[kind="secondary"] {{
            font-size: 0 !important;
        }}
        div[data-testid="stFileUploader"] button[kind="secondary"]::before {{
            content: "{browse_text}";
            font-size: 0.875rem;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )

def upload_subtitles(label, hint, new_input=False):
    """Subtitles of the user for the input. True when they were added, the page has to run again then."""
    with st.container(key="subtitle_upload"):
        uploaded_file = st.file_uploader(label, type=["srt"], help=hint)
    if not uploaded_file:
        return False
    try:
        read_cues(uploaded_file.getvalue())
    except ValueError as e:
        st.error(t("These subtitles can not be used: {error}").replace("{error}", str(e)))
        return False
    if new_input and os.path.exists(OUTPUT_DIR):
        shutil.rmtree(OUTPUT_DIR)
    add_input_subtitles(uploaded_file.name.replace(' ', '_'), uploaded_file.getvalue())
    return True


def input_subtitles_section(media_type):
    """The subtitles that come with the input, or the place to add them before the recognition."""
    subtitle_file = find_subtitle_file()
    if subtitle_file:
        text = "Subtitles `{file}` are translated as they are, no video is generated." if media_type == "subtitle" \
            else "Subtitles `{file}` are used instead of the recognition, with their own lines and times."
        st.info(t(text).replace("{file}", os.path.basename(subtitle_file)))
        if load_key("whisper.language") == "auto":
            st.warning(t("The language of subtitles can not be detected. Select their language as `Recog Lang` in the settings."))
    elif not os.path.exists(_2_CLEANED_CHUNKS):
        with st.expander(t("Use existing subtitles")):
            _inject_file_uploader_i18n()
            if upload_subtitles(t("Subtitles (SRT)"), t("They are used instead of the recognition, with their own lines and times")):
                st.rerun()


def download_video_section():
    st.header(t("a. Download or Upload Video"))
    with st.container(border=True):
        try:
            media_file, media_type = find_media_file()
            if media_type == "video":
                st.video(media_file)
            elif media_type == "audio":
                st.audio(media_file)
            input_subtitles_section(media_type)
            if st.button(t("Delete and Reselect"), key="delete_video_button"):
                os.remove(media_file)
                if os.path.exists(OUTPUT_DIR):
                    shutil.rmtree(OUTPUT_DIR)
                st.session_state.pop("_processed_upload_id", None)
                st.session_state.pop("_youtube_metadata_preview", None)
                sleep(1)
                st.rerun()
            return True
        except ValueError as e:
            if "No media file found" not in str(e):
                st.error(t("Media file detection failed: {error}").replace("{error}", str(e)))
                if st.button(t("Clear output and reselect"), key="clear_output_button"):
                    if os.path.exists(OUTPUT_DIR):
                        shutil.rmtree(OUTPUT_DIR)
                    st.session_state.pop("_processed_upload_id", None)
                    st.rerun()
                return False
        except Exception:
            pass

        col1, col2 = st.columns([3, 1])
        with col1:
            url = st.text_input(t("Enter YouTube link:"))
        with col2:
            res_dict = {
                "360p": "360",
                "1080p": "1080",
                t("Best"): "best"
            }
            target_res = load_key("ytb_resolution")
            res_options = list(res_dict.keys())
            default_idx = list(res_dict.values()).index(target_res) if target_res in res_dict.values() else 0
            res_display = st.selectbox(t("Resolution"), options=res_options, index=default_idx)
            res = res_dict[res_display]
        with st.expander(t("Youtube Settings")):
            cookies_path = st.text_input(
                t("Cookies Path"),
                value=load_key("youtube.cookies_path") or "",
                placeholder="cookies.txt",
                help=t("Path of a cookies.txt file exported from your browser, for videos that require sign-in"),
            )
            if cookies_path != (load_key("youtube.cookies_path") or ""):
                update_key("youtube.cookies_path", cookies_path)

        preview = st.session_state.get("_youtube_metadata_preview")
        if preview and preview.get("url") != url:
            st.session_state.pop("_youtube_metadata_preview", None)
            preview = None

        if st.button(t("Get Video Info"), key="get_video_info_button", width="stretch"):
            st.session_state.pop("_youtube_metadata_preview", None)
            if not url:
                st.warning(t("Please enter a YouTube link."))
            else:
                with st.spinner(t("Fetching video information...")):
                    try:
                        metadata = get_video_info_ytdlp(url)
                        st.session_state["_youtube_metadata_preview"] = {
                            "url": url,
                            "metadata": metadata,
                        }
                        st.rerun()
                    except Exception as e:
                        st.error(t("Failed to fetch video information: {error}").replace("{error}", str(e)))
                        if needs_cookies(e):
                            st.info(t("This video requires sign-in. Export cookies.txt from your browser and fill in its path under Youtube Settings."))

        preview = st.session_state.get("_youtube_metadata_preview")
        if preview and preview.get("url") == url:
            _render_youtube_metadata(preview["metadata"])

        if st.button(t("Download Video"), key="download_button", width="stretch"):
            if not url:
                st.warning(t("Please enter a YouTube link."))
            else:
                try:
                    with st.spinner(t("Downloading video...")):
                        download_video_ytdlp(url, resolution=res)
                except Exception as e:
                    st.error(f"{t('Download failed')}: {e}")
                    if needs_cookies(e):
                        st.info(t("This video requires sign-in. Export cookies.txt from your browser and fill in its path under Youtube Settings."))
                    return False
                st.session_state.pop("_youtube_metadata_preview", None)
                st.rerun()

        _inject_file_uploader_i18n()
        uploaded_file = st.file_uploader(t("Upload local media file"), type=load_key("allowed_video_formats") + load_key("allowed_audio_formats"))
        if uploaded_file:
            upload_id = f"{uploaded_file.name}:{uploaded_file.size}"
            if st.session_state.get("_processed_upload_id") == upload_id:
                try:
                    find_media_file()
                    st.warning(t("Upload was already processed. Delete and reselect to upload again."))
                    return False
                except Exception:
                    st.session_state.pop("_processed_upload_id", None)

            if os.path.exists(OUTPUT_DIR):
                shutil.rmtree(OUTPUT_DIR)
            os.makedirs(OUTPUT_DIR, exist_ok=True)

            raw_name = uploaded_file.name.replace(' ', '_')
            name, ext = os.path.splitext(raw_name)
            clean_name = re.sub(r'[^\w\-_\.]', '', name) + ext.lower()
                
            with open(os.path.join(OUTPUT_DIR, clean_name), "wb") as f:
                f.write(uploaded_file.getbuffer())

            media_path = os.path.join(OUTPUT_DIR, clean_name)
            media_ext = ext.lower().lstrip(".")
            media_type = "video" if media_ext in load_key("allowed_video_formats") else "audio"
            write_input_manifest(media_path, media_type)

            st.session_state["_processed_upload_id"] = upload_id
            st.session_state.pop("_youtube_metadata_preview", None)
            st.rerun()

        if upload_subtitles(t("Or upload subtitles without a video (SRT)"),
                            t("The subtitles are translated with their own lines and times. For a video with these subtitles, upload the video first and add the subtitles below it"),
                            new_input=True):
            st.rerun()
        return False

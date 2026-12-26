"""Settings widgets save what the user changed, also into a config.yaml from before the setting."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core.utils import config_utils


@pytest.fixture
def config(monkeypatch, tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("known: 'old'  # kept\nflag: false\nmode: 'gone'\n", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(path))
    return path


def _page():
    import streamlit as st
    from core.st_utils.config_widgets import config_input, config_select, config_toggle

    config_input("Known", "known")
    config_input("New", "section.deep.text", rerun=True)
    config_toggle("Flag", "flag")
    config_toggle("New flag", "section.flag", default=True)
    options = {"a": "Label A", "b": "Label B"}
    config_select("With default", "section.mode", options, default="b")
    st.text(f"selected: {config_select('Without default', 'mode', options)}")


def test_defaults_are_shown_and_nothing_is_written(config):
    before = config.read_text(encoding="utf-8")
    app = AppTest.from_function(_page).run()
    assert not app.exception
    assert [box.value for box in app.text_input] == ["old", ""]
    assert [box.value for box in app.toggle] == [False, True]
    assert [box.value for box in app.selectbox] == ["b", None]
    assert app.selectbox[0].options == ["Label A", "Label B"]
    assert config.read_text(encoding="utf-8") == before


def test_changes_are_saved_and_missing_sections_are_created(config):
    app = AppTest.from_function(_page).run()
    app.text_input[0].input(" new ").run()
    app.text_input[1].input("text").run()
    app.toggle[0].set_value(True).run()
    app.toggle[1].set_value(False).run()
    app.selectbox[0].select("a").run()
    app.selectbox[1].select("b").run()
    assert not app.exception
    assert app.text[0].value == "selected: b"
    assert config_utils.load_key("section") == {"deep": {"text": "text"}, "flag": False, "mode": "a"}
    assert (config_utils.load_key("known"), config_utils.load_key("flag"), config_utils.load_key("mode")) == ("new", True, "b")
    assert "# kept" in config.read_text(encoding="utf-8")


def test_source_language_is_saved_with_the_detected_one(config):
    config_utils.save_settings({"whisper.language": "ja"})
    assert config_utils.load_key("whisper") == {"language": "ja", "detected_language": "ja"}
    config_utils.save_settings({"whisper.language": "auto"})
    assert config_utils.load_key("whisper") == {"language": "auto", "detected_language": "ja"}


@pytest.mark.parametrize("name,expected", [
    ("My clip (1).MP4", ("output/My_clip_1.mp4", "video")),
    ("dub.mp3", ("output/input_dub.mp3", "audio")),
    ("Output_Sub.mp4", ("output/input_Output_Sub.mp4", "video")),
    ("???.wav", ("output/video.wav", "audio")),
    ("视频.mkv", ("output/视频.mkv", "video")),
])
def test_uploads_never_take_the_name_of_an_output(name, expected):
    from core._1_ytdlp import input_destination
    path, kind = input_destination(name)
    assert (Path(path).as_posix(), kind) == expected


def test_deleting_the_dubbing_removes_its_results_only(monkeypatch, tmp_path):
    from core.utils.delete_retry_dubbing import DUBBING_FILES, delete_dubbing_files
    monkeypatch.chdir(tmp_path)
    segments = Path("output/audio/segs")
    segments.mkdir(parents=True)
    kept = [Path("output/trans.srt"), Path("output/audio/raw.mp3")]
    for path in [*map(Path, DUBBING_FILES), *kept, segments / "1.wav"]:
        path.touch()
    delete_dubbing_files()
    delete_dubbing_files()  # nothing left to delete is not an error
    assert sorted(p for p in Path("output").rglob("*") if p.is_file()) == sorted(kept)

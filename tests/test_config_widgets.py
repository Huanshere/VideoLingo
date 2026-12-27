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
    from core.utils.delete_retry_dubbing import DUBBING_DIRS, DUBBING_FILES, delete_dubbing_files
    monkeypatch.chdir(tmp_path)
    kept = [
        Path("output/trans.srt"), Path("output/audio/raw.mp3"),
        Path("output/audio/trans_subs_for_audio.srt"), Path("output/ass/subtitle/0.ass"),
    ]
    for path in [*map(Path, DUBBING_FILES), *kept, *(Path(d) / "1.wav" for d in DUBBING_DIRS)]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    delete_dubbing_files()
    delete_dubbing_files()  # nothing left to delete is not an error
    assert sorted(p for p in Path("output").rglob("*") if p.is_file()) == sorted(kept)


def test_config_is_parsed_once_per_version(config, monkeypatch):
    parses = []
    load = config_utils.yaml.load
    monkeypatch.setattr(config_utils.yaml, "load", lambda file: parses.append(1) or load(file))
    config_utils.save_settings({"list": ["a"]})
    parses.clear()
    config_utils.load_key("list").append("b")  # a caller's change stays with the caller
    assert config_utils.load_key("list") == ["a"]
    assert len(parses) == 1
    config.write_text("known: 'edited by hand'\n", encoding="utf-8")
    assert config_utils.load_key("known") == "edited by hand"


class _Service:
    """Stands in for the OpenAI client."""
    models_offered = ["model-b", "model-a"]

    def __init__(self, **settings):
        self.settings = settings

    def with_options(self, **options):
        return self

    @property
    def models(self):
        from types import SimpleNamespace
        if self.settings["api_key"] == "wrong":
            raise PermissionError("401 invalid key")
        return SimpleNamespace(list=lambda: [SimpleNamespace(id=name) for name in self.models_offered])


def test_model_box_lists_searches_and_accepts_any_name(monkeypatch, tmp_path):
    import sys
    import core.utils  # noqa: F401
    ask_gpt = sys.modules["core.utils.ask_gpt"]
    path = tmp_path / "config.yaml"
    path.write_text("api:\n  key: right\n  base_url: https://api.example.com\n  model: my-own-model\n", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(path))
    monkeypatch.setattr(ask_gpt, "OpenAI", _Service)
    ask_gpt._client.cache_clear()

    def page():
        from core.st_utils.sidebar_setting import model_settings
        model_settings()

    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception
    assert (app.selectbox[0].value, app.selectbox[0].options) == ("my-own-model", ["my-own-model"])
    app.button[0].click().run()
    assert app.selectbox[0].options == ["my-own-model", "model-a", "model-b"]
    app.selectbox[0].select("model-a").run()
    assert config_utils.load_key("api.model") == "model-a"
    app.selectbox[0].options.append("typed-by-hand")  # AppTest cannot type a new option itself
    app.selectbox[0].set_value("typed-by-hand").run()
    assert not app.exception
    assert config_utils.load_key("api.model") == "typed-by-hand"

    # Switching BASE_URL drops the model list of the previous service.
    config_utils.save_settings({"api.base_url": "https://other.example.com"})
    app.run()
    assert app.selectbox[0].options == ["typed-by-hand"]

    app.button[0].click().run()
    assert "model-b" in app.selectbox[0].options
    config_utils.update_key("api.key", "wrong")
    app.run()
    assert app.selectbox[0].options == ["typed-by-hand"]
    app.button[0].click().run()
    assert "401 invalid key" in app.error[0].value


def test_config_dump_failure_keeps_original(config, monkeypatch):
    before = config.read_bytes()
    def interrupted(data, output):
        output.write('partial')
        raise OSError('interrupted')
    monkeypatch.setattr(config_utils.yaml, 'dump', interrupted)
    with pytest.raises(OSError, match='interrupted'):
        config_utils.save_settings({'known': 'new'})
    assert config.read_bytes() == before
    assert list(config.parent.iterdir()) == [config]


def test_bind_mounted_config_keeps_inode_and_saves_changes(config, monkeypatch):
    import errno
    import os

    inode = config.stat().st_ino
    assert config_utils.load_key("known") == "old"

    def mounted(source, target):
        raise OSError(errno.EBUSY, "Device or resource busy")

    monkeypatch.setattr(os, "replace", mounted)
    config_utils.save_settings({"known": "x"})
    assert config.stat().st_ino == inode
    assert config_utils.load_key("known") == "x"
    assert "# kept" in config.read_text(encoding="utf-8")
    assert list(config.parent.iterdir()) == [config]


def test_other_replace_errors_leave_config_intact(config, monkeypatch):
    import os

    def denied(source, target):
        raise PermissionError("denied")

    before = config.read_bytes()
    monkeypatch.setattr(os, "replace", denied)
    with pytest.raises(PermissionError):
        config_utils.save_settings({"known": "new"})
    assert config.read_bytes() == before
    assert list(config.parent.iterdir()) == [config]

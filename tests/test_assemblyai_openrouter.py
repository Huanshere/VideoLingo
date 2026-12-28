import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import _2_asr as asr
from core.asr_backend import assemblyai_openrouter as backend
from core.asr_backend import transcription_cache as cache

ROOT = Path(__file__).resolve().parents[1]
WAV = b"\x00" * (44 + 32000 * 10)  # 10 s
WORDS = [{"word": "Hello", "start": 0.5, "end": 0.9}, {"word": "world.", "start": 1.0, "end": 1.4}]


def _response(status=200, body=None):
    body = {"text": "Hello world.", "words": WORDS} if body is None else body
    return SimpleNamespace(status_code=status, ok=status < 400, text=str(body), json=lambda: body)


@pytest.fixture
def service(monkeypatch):
    settings = {"whisper.openrouter_api_key": "router-key", "whisper.language": "en", "api.key": "llm-key"}
    state = SimpleNamespace(settings=settings, responses=[], calls=[])

    def post(url, headers, json, timeout):
        state.calls.append(SimpleNamespace(url=url, headers=headers, json=json))
        reply = state.responses.pop(0) if state.responses else _response()
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(backend, "load_key", settings.__getitem__)
    monkeypatch.setattr(backend, "load_key_or", lambda key, default: settings.get(key, default))
    monkeypatch.setattr(backend, "check_cancel", lambda: None)
    monkeypatch.setattr(backend, "audio_slice_wav", lambda path, start, end: WAV)
    monkeypatch.setattr(backend.requests, "post", post)
    monkeypatch.setattr(backend.time, "sleep", lambda seconds: None)
    return state


def _transcribe(start=100.0, end=110.0):
    return backend.transcribe_audio_assemblyai("raw.mp3", "vocal.mp3", start, end)


def test_request_and_word_times_on_the_whole_timeline(service):
    result = _transcribe()

    call = service.calls[0]
    assert call.url == "https://openrouter.ai/api/v1/audio/transcriptions"
    assert call.headers["Authorization"] == "Bearer router-key"
    assert call.json["model"] == "assemblyai/universal-3-5-pro" and call.json["language"] == "en"
    assert base64.b64decode(call.json["input_audio"]["data"]) == WAV
    assert result == {"language": "en", "segments": [{
        "text": "Hello world.", "start": 100.5, "end": 101.4,
        "words": [{"word": "Hello", "start": 100.5, "end": 100.9}, {"word": "world.", "start": 101.0, "end": 101.4}]}]}
    assert cache.valid_result(result)


@pytest.mark.parametrize("key", ["", "your_openrouter_key"])
def test_the_llm_key_is_never_sent_to_openrouter(service, key):
    service.settings["whisper.openrouter_api_key"] = key

    with pytest.raises(ValueError, match="whisper.openrouter_api_key"):
        _transcribe()
    assert not service.calls


@pytest.mark.parametrize("words", [
    [{"text": "Hello", "start": 500, "end": 900}, {"text": "world.", "start": 1000, "end": 1400}],
    [{"text": "Hi", "start": 20, "end": 170}],
])
def test_times_in_milliseconds_are_converted(service, words):
    service.responses = [_response(body={"text": "x", "words": words})]

    result = _transcribe(0.0, 10.0)

    assert [(w["start"], w["end"]) for w in result["segments"][0]["words"]] == [
        (w["start"] / 1000, w["end"] / 1000) for w in words]


@pytest.mark.parametrize("words", [[], [{"word": "Hello", "start": None, "end": None}]])
def test_text_without_word_times_is_an_error(service, words):
    service.responses = [_response(body={"text": "Hello world.", "language": "en", "words": words})]

    with pytest.raises(ValueError, match="timestamp"):
        _transcribe()


@pytest.mark.parametrize('start,end', [(8, 11.1), (8, 11), (5, 3), (-1, 3), (2, float('nan')), (0, 12000)])
def test_invalid_times_do_not_rescale_the_other_words(start, end):
    words = [WORDS[0], {'word': 'late', 'start': start, 'end': end}]
    with pytest.raises(ValueError, match='timestamp'):
        backend.to_whisper({'words': words}, 0, 10, 'en')


def test_silence_has_no_segments(service):
    service.responses = [_response(body={"text": "", "words": []})]

    assert _transcribe() == {"segments": [], "language": "en"}


@pytest.mark.parametrize("language, message", [
    ("auto", "instead of auto"), ("zh", "no word timestamps"), ("ja", "no word timestamps")])
def test_languages_without_usable_timing_fail_before_preparing_audio(service, monkeypatch, language, message):
    # OpenRouter reports no language, and returns Chinese and Japanese as one word per clip
    service.settings["whisper.language"] = language
    monkeypatch.setattr(asr, "load_key", lambda key: {"runtime": "assemblyai"})
    monkeypatch.setattr(asr, "find_media_file", lambda: pytest.fail("media was prepared"))

    with pytest.raises(ValueError, match=message):
        asr.transcribe.__wrapped__()
    assert not service.calls


def test_temporary_errors_are_retried_and_others_are_not(service):
    service.responses = [backend.requests.ConnectionError(), _response(503, {}), _response()]
    assert _transcribe()["segments"] and len(service.calls) == 3

    service.calls.clear()
    service.responses = [_response(402, {"error": "no credits"})]
    with pytest.raises(RuntimeError, match="no credits left"):
        _transcribe()
    service.responses = [_response(400, {"error": "bad router-key"})]
    with pytest.raises(RuntimeError, match=r"HTTP 400 .*bad \[REDACTED\]"):
        _transcribe()
    assert len(service.calls) == 2


def test_only_assemblyai_models_are_accepted(service):
    service.settings["whisper.assemblyai_model"] = "microsoft/mai-transcribe-2"
    with pytest.raises(ValueError, match="AssemblyAI model"):
        backend.configured_model()


def test_missing_key_fails_before_preparing_audio(service, monkeypatch):
    service.settings["whisper.openrouter_api_key"] = ""
    monkeypatch.setattr(asr, "load_key", lambda key: {"runtime": "assemblyai"})
    monkeypatch.setattr(asr, "find_media_file", lambda: pytest.fail("media was prepared"))

    with pytest.raises(ValueError, match="whisper.openrouter_api_key"):
        asr.transcribe.__wrapped__()


def test_long_audio_without_a_pause_stays_below_the_request_limit(tmp_path):
    from pydub.generators import Sine
    from core.asr_backend.audio_preprocess import split_audio

    path = tmp_path / "tone.wav"
    Sine(440).to_audio_segment(duration=330_000).set_frame_rate(8000).export(path, format="wav")

    segments = split_audio(str(path), target_len=backend.SPLIT_TARGET, win=backend.SPLIT_WINDOW)

    assert max(end - start for start, end in segments) <= 115
    assert segments[0][0] == 0 and segments[-1][1] == pytest.approx(330, abs=0.1)
    assert all(a[1] == b[0] for a, b in zip(segments, segments[1:]))


def test_cache_tracks_the_model_but_not_the_key(tmp_path):
    media = tmp_path / "audio.wav"
    media.write_bytes(b"audio")
    whisper = {"runtime": "assemblyai", "language": "en", "model": "large-v3", "openrouter_api_key": "one"}
    key = cache.cache_key(media, whisper, False)

    assert key == cache.cache_key(media, dict(whisper, openrouter_api_key="two", model="tiny"), False)
    assert key != cache.cache_key(media, dict(whisper, assemblyai_model="assemblyai/universal-3-6-pro"), False)
    assert key != cache.cache_key(media, dict(whisper, language="de"), False)


def test_sidebar_adds_the_key_to_an_older_config(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from core.utils import config_utils

    config = tmp_path / "config.yaml"
    data = config_utils.yaml.load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    data["whisper"].pop("openrouter_api_key")
    data["whisper"].pop("assemblyai_model")
    with config.open("w", encoding="utf-8") as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(config))

    app = AppTest.from_file(ROOT / "st.py", default_timeout=60).run()
    app = next(item for item in app.selectbox if item.value == "local").set_value("assemblyai").run()
    assert not app.exception
    app = app.text_input(key="assemblyai_openrouter_key").set_value("test-key").run()
    assert not app.exception
    saved = config_utils.yaml.load(config.read_text(encoding="utf-8"))["whisper"]
    assert (saved["runtime"], saved["openrouter_api_key"]) == ("assemblyai", "test-key")
    assert saved["mai_openrouter_api_key"] == ""

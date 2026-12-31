"""What the speech services are asked for, and what happens when they or the user say no (offline)."""
from types import SimpleNamespace

import pandas as pd
import pytest

from core.task_runner import StopTask
from core.tts_backend import gpt_sovits_tts as sovits, sf_cosyvoice2 as cosyvoice, tts_main

# Lines without text are left out, so the first one can have any number
TASKS = pd.DataFrame({"number": [2, 4], "origin": ["First line.", "Second line."]})


def test_stop_is_not_retried_as_a_failed_line(monkeypatch, tmp_path):
    calls = []

    def stopped(*args):
        calls.append(args)
        raise StopTask()

    monkeypatch.setattr(tts_main, "load_key", lambda key: "openai_tts")
    monkeypatch.setattr(tts_main, "openai_tts", stopped)
    monkeypatch.setattr(tts_main, "ask_gpt", lambda *args, **kwargs: pytest.fail("must not ask the LLM"))
    with pytest.raises(StopTask):
        tts_main.tts_main("Hello there", str(tmp_path / "1.wav"), 1, None)
    assert len(calls) == 1


def test_nothing_is_requested_for_the_next_line_after_a_stop(monkeypatch, tmp_path):
    from core.task_runner import TaskRunner
    spoken, runner = [], TaskRunner()

    def speak(text, save_as):
        spoken.append(text)
        from pydub import AudioSegment
        AudioSegment.silent(duration=500).export(save_as, format="wav")
        runner.stop()

    monkeypatch.setattr(tts_main, "load_key", lambda key: "custom_tts")
    monkeypatch.setattr(tts_main, "custom_tts", speak)
    runner.start([("Dub", lambda: [tts_main.tts_main(text, str(tmp_path / f"{text}.wav"), 1, None)
                                   for text in ("first", "second")])])
    runner._thread.join(5)
    assert (runner.state, spoken) == ("stopped", ["first"])


def test_stop_is_not_taken_for_a_refused_trim(monkeypatch):
    from core import _8_1_audio_task as task

    def stopped(*args, **kwargs):
        raise StopTask()

    monkeypatch.setattr(task, "ESTIMATOR", object())
    monkeypatch.setattr(task, "speed_factor", {"max": 1})
    monkeypatch.setattr(task, "estimate_duration", lambda text, estimator: 10)
    monkeypatch.setattr(task, "get_subtitle_trim_prompt", lambda *args: "")
    monkeypatch.setattr(task, "ask_gpt", stopped)
    with pytest.raises(StopTask):
        task.check_len_then_trim("Please, stop!", 1)


def test_custom_tts_without_code_fails_before_an_llm_request(monkeypatch, tmp_path):
    def no_code(text, save_as):  # not the file itself: users put their own service there
        raise NotImplementedError("Add yours to core/tts_backend/custom_tts.py")

    monkeypatch.setattr(tts_main, "custom_tts", no_code)
    monkeypatch.setattr(tts_main, "load_key", lambda key: "custom_tts")
    monkeypatch.setattr(tts_main, "ask_gpt", lambda *args, **kwargs: pytest.fail("must not ask the LLM"))
    with pytest.raises(NotImplementedError, match="custom_tts.py"):
        tts_main.tts_main("Hello there", str(tmp_path / "1.wav"), 1, None)
    assert not (tmp_path / "1.wav").exists()


@pytest.mark.parametrize("mode, statuses, spoken", [
    (2, [200], [("2.wav", "First line.")]),
    (3, [200], [("4.wav", "Second line.")]),
    (3, [400, 200], [("4.wav", "Second line."), ("2.wav", "First line.")]),
])
def test_sovits_gets_the_text_of_its_reference_audio(monkeypatch, tmp_path, mode, statuses, spoken):
    sent, answers = [], iter(statuses)

    class Session:
        trust_env = True
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, json, timeout):
            assert not self.trust_env and timeout  # a proxy cannot reach 127.0.0.1
            sent.append((json["ref_audio_path"].replace("\\", "/").split("/")[-1], json["prompt_text"]))
            return SimpleNamespace(status_code=next(answers), content=b"RIFF", text="bad reference")

    config = {"target_language": "English", "whisper.language": "en",
              "gpt_sovits": {"character": "demo", "refer_mode": mode}}
    refers = tmp_path / "output/audio/refers"
    refers.mkdir(parents=True)
    for name in ("2.wav", "4.wav"):
        (refers / name).touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sovits, "start_gpt_sovits_server", lambda: None)
    monkeypatch.setattr(sovits, "load_key", config.__getitem__)
    monkeypatch.setattr(sovits.requests, "Session", Session)
    sovits.gpt_sovits_tts_for_videolingo("Hello", "out.wav", 4, TASKS)
    assert sent == spoken
    assert (tmp_path / "out.wav").read_bytes() == b"RIFF"


@pytest.mark.parametrize("clips, spoken", [
    (["2.wav", "4.wav"], ("4.wav", "Second line.")), (["2.wav"], ("2.wav", "First line.")),
])
def test_cosyvoice_gets_the_text_of_its_reference_audio(monkeypatch, tmp_path, clips, spoken):
    refers = tmp_path / "output/audio/refers"
    refers.mkdir(parents=True)
    for name in clips:
        cosyvoice.AudioSegment.silent(duration=500).export(refers / name, format="wav")
    used = []

    def prepare(path, text):
        used.append((path.name, text))
        raise ValueError("enough")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cosyvoice, "load_key", lambda key: "key")
    monkeypatch.setattr(cosyvoice, "prepare_reference", prepare)
    with pytest.raises(ValueError, match="enough"):
        cosyvoice.cosyvoice_tts_for_videolingo("Hello", "out.wav", 4, TASKS.assign(speaker_id=["A", "A"]))
    assert used == [spoken]


@pytest.fixture
def elevenlabs(monkeypatch):
    from core.asr_backend import elevenlabs_asr as backend
    state = SimpleNamespace(backend=backend, language="auto", sent=[], saved={}, reply=SimpleNamespace(
        ok=True, status_code=200, text="", json=lambda: {"language_code": "deu", "words": []}))
    monkeypatch.setattr(backend, "audio_slice_wav", lambda *args: b"RIFF")
    monkeypatch.setattr(backend, "load_key", lambda key: state.language if key == "whisper.language" else "key")
    monkeypatch.setattr(backend, "update_key", state.saved.__setitem__)
    monkeypatch.setattr(backend.requests, "post", lambda url, **kwargs: state.sent.append(kwargs) or state.reply)
    return state


@pytest.mark.parametrize("language, sent", [("auto", None), ("de", "de")])
def test_elevenlabs_detects_the_language_when_none_is_set(elevenlabs, language, sent):
    elevenlabs.language = language
    result = elevenlabs.backend.transcribe_audio_elevenlabs("raw.mp3", "vocal.mp3", 0, 1)
    assert elevenlabs.sent[0]["data"]["language_code"] == sent and elevenlabs.sent[0]["timeout"]
    assert elevenlabs.sent[0]["data"]["model_id"] == "scribe_v3"
    assert elevenlabs.sent[0]["data"]["timestamps_granularity"] == "word"
    assert result["language"] == "de" and elevenlabs.saved == {"whisper.detected_language": "de"}


def test_elevenlabs_scribe_v3_preserves_timestamps_and_speakers(elevenlabs):
    elevenlabs.reply.json = lambda: {
        "language_code": "eng", "text": "Hello world! Hi",
        "words": [
            {"text": "Hello", "type": "word", "start": 0.1, "end": 0.5, "speaker_id": "speaker_0"},
            {"text": " ", "type": "spacing", "start": None, "end": None},
            {"text": "world!", "type": "word", "start": 0.6, "end": 1.0, "speaker_id": "speaker_0"},
            {"text": " ", "type": "spacing"},
            {"text": "Hi", "type": "word", "start": 1.2, "end": 1.5, "speaker_id": "speaker_1"},
        ],
    }
    result = elevenlabs.backend.transcribe_audio_elevenlabs("raw.mp3", "vocal.mp3", 10, 12)
    assert result["language"] == "en"
    first, second = result["segments"]
    assert (first["text"], first["speaker_id"]) == ("Hello world!", "speaker_0")
    assert first["words"][0]["start"] == pytest.approx(10.1)
    assert first["words"][-1]["end"] == pytest.approx(11.0)
    assert (second["text"], second["speaker_id"]) == ("Hi", "speaker_1")
    assert second["start"] == pytest.approx(11.2)


def test_elevenlabs_reports_the_error_of_the_service(elevenlabs):
    elevenlabs.reply = SimpleNamespace(ok=False, status_code=401, text="invalid api key", json=lambda: {"detail": {}})
    with pytest.raises(RuntimeError, match="HTTP 401 invalid api key"):
        elevenlabs.backend.transcribe_audio_elevenlabs("raw.mp3", "vocal.mp3", 0, 1)
    assert not elevenlabs.saved

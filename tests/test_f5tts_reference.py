"""F5-TTS uploads the speaker of each video once."""
import pandas as pd
import pytest

from core.tts_backend import _302_f5tts as f5


@pytest.fixture
def uploads(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(f5, "_AUDIO_REFERS_DIR", str(tmp_path))
    monkeypatch.setattr(f5, "UPLOADED_REFER", (None, None))
    monkeypatch.setattr(f5, "_get_ref_audio", lambda task_df: "refer.wav")
    monkeypatch.setattr(f5, "normalize_audio_volume", lambda source, target: target)
    monkeypatch.setattr(f5, "upload_file_to_302", lambda path: sent.append(path) or f"https://file/{len(sent)}")
    monkeypatch.setattr(f5, "_f5_tts", lambda text, refer_url, save_path: refer_url)
    return sent


def test_the_next_video_uses_its_own_speaker(uploads, tmp_path):
    tasks = pd.DataFrame({"number": [1, 2], "duration": [5, 5]})
    speak = lambda: f5.f5_tts_for_videolingo("Hi", "out.wav", 2, tasks)
    for name in ("1.wav", "2.wav"):
        (tmp_path / name).write_bytes(b"first speaker")
    assert [speak(), speak()] == ["https://file/1"] * 2
    (tmp_path / "2.wav").write_bytes(b"another speaker")  # not every reference starts with the first line
    assert speak() == "https://file/2"
    assert len(uploads) == 2


def test_parallel_lines_share_one_upload(uploads, monkeypatch, tmp_path):
    import time
    from concurrent.futures import ThreadPoolExecutor

    (tmp_path / "1.wav").write_bytes(b"speaker")
    tasks = pd.DataFrame({"number": [1], "duration": [9]})
    monkeypatch.setattr(f5, "_get_ref_audio", lambda task_df: time.sleep(0.1) or "refer.wav")
    with ThreadPoolExecutor(4) as pool:
        urls = list(pool.map(lambda i: f5.f5_tts_for_videolingo("Hi", "out.wav", 1, tasks), range(4)))
    assert urls == ["https://file/1"] * 4 and len(uploads) == 1


def test_a_failed_upload_is_an_error_and_is_tried_again(uploads, monkeypatch, tmp_path):
    (tmp_path / "1.wav").write_bytes(b"speaker")
    tasks = pd.DataFrame({"number": [1], "duration": [9]})
    monkeypatch.setattr(f5, "upload_file_to_302", lambda path: None)
    with pytest.raises(ValueError, match="302.ai"):
        f5.f5_tts_for_videolingo("Hi", "out.wav", 1, tasks)
    monkeypatch.setattr(f5, "upload_file_to_302", lambda path: "https://file/ok")
    assert f5.f5_tts_for_videolingo("Hi", "out.wav", 1, tasks) == "https://file/ok"


def test_content_change_with_preserved_metadata_replaces_voice(uploads, tmp_path):
    import os
    from pydub.generators import Sine

    tasks = pd.DataFrame({"number": [1, 2], "duration": [9, 2]})
    clip = tmp_path / "1.wav"
    for i, freq in enumerate((440, 880), 1):
        Sine(freq).to_audio_segment(duration=500).export(clip, format="wav").close()
        os.utime(clip, (1700000000, 1700000000))
        assert f5.f5_tts_for_videolingo("Hi", "out.wav", 1, tasks) == f"https://file/{i}"
    assert len(uploads) == 2


def test_stop_during_normalization_prevents_upload(uploads, monkeypatch, tmp_path):
    from core.task_runner import TaskRunner, StopTask
    runner = TaskRunner()
    runner.state = "running"
    runner._pause_event.set()
    monkeypatch.setattr(TaskRunner, "_current", runner)
    (tmp_path / "1.wav").write_bytes(b"speaker")
    monkeypatch.setattr(f5, "normalize_audio_volume", lambda source, target: runner.stop() or target)
    with pytest.raises(StopTask):
        f5.f5_tts_for_videolingo("Hi", "out.wav", 1, pd.DataFrame({"number": [1], "duration": [9]}))
    assert not uploads


def test_real_merged_audio_reuses_only_same_ordered_clips(monkeypatch, tmp_path):
    import io
    from types import SimpleNamespace
    import numpy as np
    from pydub import AudioSegment
    from pydub.generators import Sine

    monkeypatch.setattr(f5, "_AUDIO_REFERS_DIR", str(tmp_path))
    monkeypatch.setattr(f5, "UPLOADED_REFER", (None, None))
    monkeypatch.setattr(f5, "load_key", lambda key: "offline")
    monkeypatch.setattr(f5, "_f5_tts", lambda text, refer_url, save_path: refer_url)
    captured = []

    def upload(*args, **kwargs):
        raw = kwargs["files"][0][1][1].read()
        sound = AudioSegment.from_wav(io.BytesIO(raw))
        samples = sound[:400].get_array_of_samples()
        captured.append(round(np.argmax(abs(np.fft.rfft(samples))) * sound.frame_rate / len(samples)))
        return SimpleNamespace(status_code=200, json=lambda: {"code": 200, "data": f"ref-{len(captured)}"})

    monkeypatch.setattr(f5.requests, "request", upload)
    for number, freq in [(1, 440), (2, 880)]:
        Sine(freq, sample_rate=16000).to_audio_segment(duration=500).export(
            tmp_path / f"{number}.wav", format="wav").close()
    tasks = pd.DataFrame({"number": [1, 2], "duration": [.5, .5]})
    for frame, expected in [(tasks, "ref-1"), (tasks.copy(), "ref-1"), (tasks.iloc[::-1], "ref-2")]:
        assert f5.f5_tts_for_videolingo("Hi", "out.wav", 1, frame) == expected
    assert captured == [440, 880]

"""The LLM log, the merged dub and audio durations give the same results without the repeated work."""
import json
import shutil
import sys

import pytest
from pydub import AudioSegment
from pydub.generators import Sine

import core.utils  # noqa: F401

llm = sys.modules["core.utils.ask_gpt"]


@pytest.fixture
def log(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "_answers", {})
    return tmp_path / "output/gpt_log/step.json"


def _save(prompt, resp, title="step"):
    llm._save_cache("model", prompt, "raw 内容", "json", resp, log_title=title)


def test_log_stays_a_json_list(log):
    for number in range(3):
        assert llm._load_cache(f"p{number}", "json", "step") is False
        _save(f"p{number}", {"n": number, "text": "你好]}"})
    entries = json.loads(log.read_text(encoding="utf-8"))
    assert [entry["resp"]["n"] for entry in entries] == [0, 1, 2]
    assert log.read_text(encoding="utf-8") == json.dumps(entries, ensure_ascii=False, indent=4)


@pytest.mark.parametrize("old", [
    "", "  \n", "\ufeff", "[]", "\ufeff[]",
    '[\r\n    {"prompt": "old", "resp_type": "json", "resp": {"n": 9}}\r\n]',
    '[{"prompt": "old", "resp_type": "json", "resp": {"n": 9}}]   \n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n',
])
def test_logs_of_earlier_versions_are_continued(log, old):
    log.parent.mkdir(parents=True)
    log.write_bytes(old.encode())
    assert llm._load_cache("new", "json", "step") is False
    _save("new", {"n": 1})
    entries = json.loads(log.read_text(encoding="utf-8"))
    assert entries[-1]["prompt"] == "new" and len(entries) == 1 + ("old" in old)
    assert llm._load_cache("old", "json", "step") == ({"n": 9} if "old" in old else False)
    assert llm._load_cache("new", "json", "step") == {"n": 1}


def test_cache_follows_the_file_and_is_not_changed_by_callers(log, monkeypatch):
    llm._load_cache("p", "json", "step")
    answer = {"n": [1]}
    _save("p", answer)
    answer["n"].append(2)
    llm._load_cache("p", "json", "step")["n"].append(3)
    parses = []
    load = json.loads
    monkeypatch.setattr(llm.json, "loads", lambda data: parses.append(1) or load(data))
    assert llm._load_cache("p", "json", "step") == {"n": [1]}
    assert llm._load_cache("p", None, "step") is False
    assert not parses
    shutil.rmtree(log.parent)  # the project was archived
    assert llm._load_cache("p", "json", "step") is False


def test_lines_are_placed_at_their_time(monkeypatch, tmp_path):
    import core._11_merge_audio as merge
    monkeypatch.setattr(merge, "check_cancel", lambda: None)
    files = [str(tmp_path / f"{number}.wav") for number in range(4)]
    for number, rate in ((0, 24000), (2, 24000), (3, 44100)):
        Sine(440, sample_rate=rate).to_audio_segment(duration=500).export(files[number], format="wav")
    times = [[0.2504, 0.75], [1.0, 1.5], [2.0007, 2.5], [2.5, 3.0]]
    with pytest.raises(FileNotFoundError):
        merge.merge_audio_segments(files, times)
    AudioSegment.silent(duration=500).export(files[1], format="wav").close()
    merged = merge.merge_audio_segments(files, times)
    assert (merged.frame_rate, merged.channels, len(merged)) == (16000, 1, 3000)
    assert merged[:250].rms == merged[760:2000].rms == 0
    assert min(merged[260:740].rms, merged[2010:2490].rms, merged[2510:2990].rms) > 1000


def test_silent_first_clip_preserves_the_next_tone(monkeypatch, tmp_path):
    import numpy as np
    import core._11_merge_audio as merge
    monkeypatch.setattr(merge, 'check_cancel', lambda: None)
    a, b = tmp_path / 'silent.wav', tmp_path / 'tone.wav'
    AudioSegment.silent(duration=100).export(a, format='wav').close()
    Sine(7000, sample_rate=24000).to_audio_segment(duration=1000).export(b, format='wav').close()
    merged = merge.merge_audio_segments([a, b], [(0, .1), (.1, 1.1)])
    samples = merged[200:1000].get_array_of_samples()
    assert np.argmax(abs(np.fft.rfft(samples))) * merged.frame_rate / len(samples) == 7000


def test_duration_of_wav_files_needs_no_ffmpeg(monkeypatch, tmp_path):
    from core.asr_backend import audio_preprocess
    wav, mp3, streamed = (str(tmp_path / name) for name in ("a.wav", "really-mp3.wav", "streamed.wav"))
    sound = Sine(440).to_audio_segment(duration=1234)
    sound.export(wav, format="wav")
    sound.export(mp3, format="mp3")
    data = bytearray(open(wav, "rb").read())
    data[40:44] = b"\xff\xff\xff\xff"
    open(streamed, "wb").write(data)
    assert audio_preprocess.get_audio_duration(mp3) == pytest.approx(1.234, abs=0.06)
    assert audio_preprocess.get_audio_duration(streamed) == pytest.approx(1.234, abs=0.02)
    monkeypatch.setattr(audio_preprocess.subprocess, "Popen", lambda *a, **k: pytest.fail("not needed"))
    from pathlib import Path
    assert audio_preprocess.get_audio_duration(wav) == pytest.approx(1.234, abs=0.001)
    assert audio_preprocess.get_audio_duration(Path(wav)) == pytest.approx(1.234, abs=0.001)


@pytest.mark.parametrize("rate", [24000, 44100, 48000])
def test_downsampling_filters_out_of_band_tones(tmp_path, rate):
    from core._11_merge_audio import merge_audio_segments

    tone = tmp_path / "tone.wav"
    Sine(10000, sample_rate=rate).to_audio_segment(duration=500, volume=-6).export(tone, format="wav").close()
    merged = merge_audio_segments([tone], [(0, 0.5)])
    assert merged.frame_rate == 16000 and len(merged) == 500
    # Above Nyquist, 10 kHz would fold into a clearly audible 6 kHz tone.
    assert merged[50:450].dBFS < -60

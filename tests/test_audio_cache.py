from pathlib import Path

import pytest
import soundfile as sf

from core.audio_cache import valid_reference, valid_stems
from core.tts_backend import tts_main
from core.task_runner import StopTask


def test_truncated_and_wrong_duration_caches_are_not_hits(tmp_path):
    from types import SimpleNamespace
    row = SimpleNamespace(start_time="00:00:01,100", end_time="00:00:02.100")
    path = tmp_path / "clip.wav"
    sf.write(path, [0.2] * 16000, 16000)
    assert valid_reference(path, row)
    path.write_bytes(path.read_bytes()[:-10])
    assert not valid_reference(path, row)
    sf.write(path, [0.2] * 4000, 16000)
    assert not valid_reference(path, row)
    other = tmp_path / "second.wav"
    sf.write(other, [0.2] * 16000, 16000)
    assert not valid_stems(other, other, path)


def test_stop_during_stream_never_publishes_partial_file(tmp_path, monkeypatch):
    def interrupted(text, filename):
        Path(filename).write_bytes(b"RIFF")
        raise StopTask()

    out = tmp_path / "dub.wav"
    monkeypatch.setattr(tts_main, "load_key", lambda k: "custom_tts")
    monkeypatch.setattr(tts_main, "custom_tts", interrupted)
    with pytest.raises(StopTask):
        tts_main.tts_main("Hello", str(out), 1, None)
    assert not list(tmp_path.iterdir())


def test_bad_cache_is_replaced_once_then_reused(tmp_path, monkeypatch):
    out = tmp_path / "dub.wav"
    out.write_bytes(b"RIFF")
    def generate(text, path):
        assert out.read_bytes() == b"RIFF"
        sf.write(path, [0.25] * 16000, 16000)
    monkeypatch.setattr(tts_main, "load_key", lambda k: "custom_tts")
    monkeypatch.setattr(tts_main, "custom_tts", generate)
    for _ in range(2):
        tts_main.tts_main("Hello", str(out), 1, None)
        assert sf.info(out).frames == 16000


def test_existing_short_raw_cache_is_rebuilt_then_kept(tmp_path, monkeypatch):
    from core.asr_backend import audio_preprocess as audio
    monkeypatch.chdir(tmp_path)
    raw = Path(audio._RAW_AUDIO_FILE)
    raw.parent.mkdir(parents=True)
    sf.write("source.wav", [0.25] * 32000, 16000)
    sf.write(raw, [0.25] * 4000, 16000, format="WAV")
    monkeypatch.setattr(audio, "raw_audio_settings", lambda: (32000, "128k"))
    audio.convert_video_to_audio("source.wav")
    assert sf.info(raw).duration == pytest.approx(2, abs=.1)
    stamp = raw.stat().st_mtime_ns
    audio.convert_video_to_audio("source.wav")
    assert raw.stat().st_mtime_ns == stamp

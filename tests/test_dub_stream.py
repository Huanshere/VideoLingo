from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pydub import AudioSegment
from pydub.generators import Sine

from core import _11_merge_audio as merge


def tone(path, freq, duration=1000):
    path.parent.mkdir(exist_ok=True, parents=True)
    Sine(freq, sample_rate=16000).to_audio_segment(duration=duration, volume=-10).export(path, format="wav").close()
    return path


def test_overlap_preserves_both_onsets_and_tail(tmp_path):
    files = [tone(tmp_path / f"{i}.wav", i) for i in (400, 700)]
    audio = merge.merge_audio_segments(files, [(0, 1), (.5, 1.5)])
    assert len(audio) == 1500
    for i, expected in enumerate(({400}, {400, 700}, {700})):
        spectrum = abs(np.fft.rfft(audio[i * 500:(i + 1) * 500].get_array_of_samples()))
        assert set(np.flatnonzero(spectrum > spectrum.max() / 2) * 2) == expected


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path("output/audio/segs").mkdir(parents=True)
    df = pd.DataFrame([dict(number=7, lines=["dub"], src_lines=["source"], new_sub_times=[[.5, 1.5]])])
    df.to_excel(merge._8_1_AUDIO_TASK, index=False)
    for path in (merge.DUB_VOCAL_FILE, merge.DUB_SUB_FILE, merge.DUB_SRC_SUB_FILE):
        Path(path).write_bytes(b"old")
    return Path("output/audio/segs/7_0.wav")


@pytest.mark.parametrize("broken", [False, True])
def test_restore_without_tts(project, broken):
    if broken:
        tone(project, 440, 100)
    tone(Path("output/audio/tmp/7_0_temp.wav"), 700)
    merge.merge_full_audio()
    audio = AudioSegment.from_mp3(merge.DUB_VOCAL_FILE)
    assert abs(len(audio) - 1500) < 10
    assert audio[:400].rms < 10 and audio[600:1400].rms > 1000
    assert "source" in Path(merge.DUB_SRC_SUB_FILE).read_text()
    assert "dub" in Path(merge.DUB_SUB_FILE).read_text()


@pytest.mark.parametrize("failure", ["missing", "publish", "cancel", "wrong_duration"])
def test_previous_outputs_survive_failure(project, monkeypatch, failure):
    if failure == "publish":
        tone(project, 440)
        replace = merge.os.replace

        def fail_on_sub(src, dest):
            if Path(dest) == Path(merge.DUB_SUB_FILE):
                raise OSError("disk full")
            replace(src, dest)
        monkeypatch.setattr(merge.os, "replace", fail_on_sub)
    elif failure == "cancel":
        def stop():
            raise RuntimeError("cancel")
        monkeypatch.setattr(merge, "check_cancel", stop)
    elif failure == "wrong_duration":
        tone(Path("output/audio/tmp/7_0_temp.wav"), 440, 100)
    with pytest.raises((OSError, ValueError, RuntimeError)):
        merge.merge_full_audio()
    for path in (merge.DUB_VOCAL_FILE, merge.DUB_SUB_FILE, merge.DUB_SRC_SUB_FILE):
        assert Path(path).read_bytes() == b"old"


def test_long_pause_is_written_in_bounded_blocks(tmp_path):
    class Sink:
        size = 0

        def write(self, data):
            assert len(data) <= 32000
            self.size += len(data)

    sink = Sink()
    merge._stream(sink, [tone(tmp_path / "last.wav", 500)], [(3600, 3601)])
    assert sink.size == 3601 * 32000

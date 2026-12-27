import numpy as np
import pandas as pd
import soundfile as sf
import pytest

from core import _9_refer_audio as references


@pytest.mark.parametrize("channels", [1, 2])
def test_nonchronological_overlapping_and_nested_cues(tmp_path, channels):
    rate = 32000
    audio = np.random.default_rng(1).integers(-30000, 30000, (rate * 33, channels), dtype=np.int16)
    path = tmp_path / "pcm.wav"
    sf.write(path, audio, rate)
    tasks = pd.DataFrame({
        "number": [2, 1, 3, 4], "start_time": ["00:00:10,100", "00:00:09.001", "00:00:10.100", "00:00:32.000"],
        "end_time": ["00:00:11,000", "00:00:31.001", "00:00:24.123", "00:00:34.000"],
    })
    with sf.SoundFile(path) as stream:
        clips = dict(references._clips(stream, tasks.itertuples()))
    for n, a, b in [(1, 9001, 31001), (2, 10100, 11000), (3, 10100, 24123), (4, 32000, 33000)]:
        np.testing.assert_array_equal(clips[n], audio[a*32:b*32].squeeze() / 32768)


def test_missing_mp3_clips_match_first_run(tmp_path):
    path = tmp_path / "audio.mp3"
    if "MP3" not in sf.available_formats():
        pytest.skip("libsndfile without MP3")
    sf.write(path, np.sin(np.arange(32 * 16000) * .13), 16000)
    tasks = pd.DataFrame({"number": [1, 2], "start_time": ["00:00:01.001", "00:00:20.177"],
                          "end_time": ["00:00:21.715", "00:00:28.613"]})
    def extract(df):
        with sf.SoundFile(path) as stream:
            return dict(references._clips(stream, df.itertuples()))
    np.testing.assert_array_equal(extract(tasks)[2], extract(tasks.iloc[1:])[2])
    assert references.time_to_samples("00:00:01.001", 32000) == 32032

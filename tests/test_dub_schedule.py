import random

import pandas as pd
from pydub.generators import Sine

from core.utils.dub_schedule import RATE, schedule


def test_short_burst_does_not_delay_a_later_scene():
    timeline = schedule([0, 3200, 160000, 176000], [3200, 48000, 176000, 240000],
                        [30000, 8000, 20500, 23000], 240000, 1, 1.2, 1.4)
    assert timeline[1][0] > 3200
    assert abs(timeline[2][0] - 160000) <= 3200
    assert abs(timeline[3][0] - 176000) <= 3200


def test_exact_sample_placement_never_loses_a_line():
    rng = random.Random(801)
    for _ in range(500):
        sizes = [rng.randrange(100, 32000) for _ in range(rng.randrange(1, 50))]
        horizon = sum(sizes) + rng.randrange(0, RATE)
        starts = sorted(rng.sample(range(horizon), len(sizes)))
        cursor = 0
        for (start, speed), size in zip(schedule(starts, starts[1:] + [horizon], sizes, horizon, 1, 1, 1), sizes):
            assert speed == 1 and start >= cursor
            cursor = start + size
        assert cursor <= horizon


def test_real_ffmpeg_render_matches_checkpoint(monkeypatch, tmp_path):
    from core import _10_gen_audio as audio
    monkeypatch.setattr(audio, "TEMP_FILE_TEMPLATE", str(tmp_path / "{}_temp.wav"))
    monkeypatch.setattr(audio, "OUTPUT_FILE_TEMPLATE", str(tmp_path / "{}.wav"))
    monkeypatch.setattr(audio, "TRUNCATED_LOG", str(tmp_path / "old.json"))
    monkeypatch.setattr(audio, "load_key", {"speed_factor.min": 1, "speed_factor.accept": 1.2, "speed_factor.max": 1.4}.get)
    for i in range(2):
        Sine(440, sample_rate=24000).to_audio_segment(duration=1100).export(tmp_path / f"1_{i}_temp.wav", format="wav").close()
    df = pd.DataFrame([dict(number=1, start_time="00:00:00.000", end_time="00:00:02.000",
                            lines=["one", "two"], tolerance=0., gap=0., real_dur=2.2)])
    result = audio.merge_chunks(df)
    assert 1 < result.speed_factor.iloc[0] <= 1.4
    times = result.new_sub_times.iloc[0]
    assert times[0][1] == times[1][0] and times[1][1] <= 2
    for i, (a, b) in enumerate(times):
        assert abs(audio.get_audio_duration(tmp_path / f"1_{i}.wav") - (b - a)) < 1 / RATE


def test_point_at_end_has_a_reference_window(tmp_path, monkeypatch):
    from core import _8_1_audio_task as tasks
    cue = tmp_path / "example.srt"
    cue.write_text("1\n00:00:01,000 --> 00:00:01,000\nhello\n")
    monkeypatch.setattr(tasks, "TRANS_SUBS_FOR_AUDIO_FILE", cue)
    monkeypatch.setattr(tasks, "SRC_SUBS_FOR_AUDIO_FILE", cue)
    monkeypatch.setattr(tasks, "load_key", lambda key: 1)
    assert tasks.process_srt().iloc[0].end_time == "00:00:01.100"


def test_disguised_mp3_uses_decoded_duration(tmp_path):
    from core import _10_gen_audio as audio
    from pydub import AudioSegment
    path = tmp_path / "speech.wav"
    Sine(440, sample_rate=16000).to_audio_segment(duration=501).export(path, format="mp3").close()
    clip = AudioSegment.from_file(path)
    assert round(audio._duration(path) * RATE) == int(clip.frame_count())

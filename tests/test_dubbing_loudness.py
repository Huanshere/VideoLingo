"""Real FFmpeg checks with synthetic audio; no TTS, network or service startup."""
import ast
import json
import math
from pathlib import Path
import shutil
import subprocess

import pytest
from pydub import AudioSegment
from pydub.generators import Sine


@pytest.fixture
def normalize():
    if not shutil.which('ffmpeg'):
        pytest.skip('FFmpeg is required')
    path = Path(__file__).resolve().parents[1] / 'core/_12_dub_to_vid.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name == 'normalize_dub_audio']
    namespace = dict(subprocess=subprocess, json=json, math=math, check_cancel=lambda: None)
    exec(compile(tree, str(path), 'exec'), namespace)
    return namespace['normalize_dub_audio']


def render(tmp_path, normalize, name, audio):
    source, target = tmp_path / f'{name}.wav', tmp_path / f'{name}-normalized.wav'
    audio.export(source, format='wav')
    normalize(source, target)
    output = AudioSegment.from_wav(target)
    assert output.frame_count() == audio.frame_count()
    assert output.frame_rate == audio.frame_rate
    assert output.channels == audio.channels
    return output


def test_silence_does_not_drive_speech_gain(tmp_path, normalize):
    voice = Sine(440, sample_rate=48000).to_audio_segment(duration=6000).apply_gain(-15)
    silence = AudioSegment.silent(duration=6000, frame_rate=48000)
    continuous = render(tmp_path, normalize, 'continuous', voice)
    padded = render(tmp_path, normalize, 'padded', silence + voice + silence)
    assert abs(continuous[1000:5000].dBFS - padded[7000:11000].dBFS) < 0.3
    assert padded[1000:5000].rms == 0


def test_gain_preserves_sentence_dynamics_and_peak_headroom(tmp_path, normalize):
    tone = Sine(440, sample_rate=48000).to_audio_segment(duration=3000)
    source = tone.apply_gain(-12) + tone.apply_gain(-24)
    output = render(tmp_path, normalize, 'dynamics', source)
    assert abs((output[500:2500].dBFS - output[3500:5500].dBFS) - 12) < 0.1
    assert output.max_dBFS <= -0.99


def test_transient_peak_limits_gain(tmp_path, normalize):
    tone = Sine(440, sample_rate=48000).to_audio_segment(duration=6000).apply_gain(-35)
    transient = Sine(1000, sample_rate=48000).to_audio_segment(duration=10)
    source = tone.overlay(transient, position=3000)
    output = render(tmp_path, normalize, 'transient', source)
    assert output.max_dBFS <= -0.9


def test_silent_audio_remains_silent(tmp_path, normalize):
    output = render(tmp_path, normalize, 'silence', AudioSegment.silent(duration=2000, frame_rate=48000))
    assert output.rms == 0


def test_short_stereo_clip_is_preserved(tmp_path, normalize):
    tone = Sine(440, sample_rate=44100).to_audio_segment(duration=100).apply_gain(-12)
    stereo = AudioSegment.from_mono_audiosegments(tone, tone.apply_gain(-6))
    output = render(tmp_path, normalize, 'short-stereo', stereo)
    assert abs(output.dBFS - stereo.dBFS) < 0.1


def test_ffmpeg_failure_is_reported(tmp_path, normalize):
    with pytest.raises(subprocess.CalledProcessError):
        normalize(tmp_path / 'missing.wav', tmp_path / 'output.wav')


@pytest.mark.parametrize('has_background', [True, False])
def test_final_video_merge_with_real_ffmpeg(tmp_path, monkeypatch, has_background):
    import cv2
    from core import _1_ytdlp, _12_dub_to_vid as merge

    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('FFmpeg and FFprobe are required')
    # Every generated file stays in the isolated workspace, including relative paths.
    monkeypatch.chdir(tmp_path)
    Path('output').mkdir()
    source = Path('output/source.mp4')
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                    '-i', 'color=c=black:s=320x240:r=25:d=6', '-c:v', 'mpeg4', str(source)], check=True)
    tone = Sine(440, sample_rate=48000).to_audio_segment(duration=6000).apply_gain(-18)
    tone.export('output/dub.mp3', format='mp3', bitrate='64k')
    if has_background:
        tone.apply_gain(-12).export('output/background.wav', format='wav')
    Path('output/dub.srt').write_text('1\n00:00:00,000 --> 00:00:06,000\nSynthetic test\n', encoding='utf-8')
    monkeypatch.setattr(_1_ytdlp, 'is_audio_only_input', lambda: False)
    monkeypatch.setattr(merge, 'find_video_files', lambda: str(source))
    monkeypatch.setattr(merge, '_BACKGROUND_AUDIO_FILE', 'output/background.wav')
    monkeypatch.setattr(merge, 'load_key', {'burn_subtitles': True, 'ffmpeg_gpu': False}.__getitem__)
    monkeypatch.setattr(merge, 'load_key_or', lambda key, default: default)
    monkeypatch.setattr(merge, 'check_cancel', lambda: None)
    monkeypatch.setattr(merge, 'get_subtitle_filter_candidates', lambda video, source, translation, width, height: [
        f"subtitles={translation}:force_style='FontSize=17,FontName=Arial'"])
    merge.merge_video_audio()
    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json',
                            'output/output_dub.mp4'], check=True, capture_output=True, text=True)
    streams = json.loads(probe.stdout)['streams']
    audio = next(stream for stream in streams if stream['codec_type'] == 'audio')
    video = next(stream for stream in streams if stream['codec_type'] == 'video')
    assert audio['codec_name'] == 'aac'
    assert abs(float(audio['duration']) - 6.0) < 0.1
    assert abs(float(video['duration']) - 6.0) < 0.1
    assert Path('output/normalized_dub.wav').is_file()


@pytest.mark.parametrize('separated', [False, True])
def test_original_volume_only_changes_the_requested_track(tmp_path, monkeypatch, separated):
    import numpy as np
    from core import _1_ytdlp, _12_dub_to_vid as merge

    if not shutil.which('ffmpeg'):
        pytest.skip('FFmpeg is required')
    monkeypatch.chdir(tmp_path)
    Path('output/audio').mkdir(parents=True)
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=160x120:d=3',
                    '-c:v', 'mpeg4', 'source.mp4'], check=True)
    monkeypatch.setattr(_1_ytdlp, 'is_audio_only_input', lambda: False)
    monkeypatch.setattr(merge, 'find_video_files', lambda: 'source.mp4')
    monkeypatch.setattr(merge, 'check_cancel', lambda: None)

    def tone(hz):
        return Sine(hz, sample_rate=48000).to_audio_segment(duration=3000).apply_gain(-18)

    voice, music, dub = map(tone, (440, 880, 1320))
    voice.overlay(music).export(merge._RAW_AUDIO_FILE, format='mp3')
    if separated:
        voice.export(merge._VOCAL_AUDIO_FILE, format='mp3')
        music.export(merge._BACKGROUND_AUDIO_FILE, format='mp3')
    # The dub ends before the original soundtrack.
    dub[:2400].export(merge.DUB_AUDIO, format='mp3')

    def levels(volume):
        config = 'burn_subtitles: false\nffmpeg_gpu: false\n'
        if volume is not None:
            config += f'dub_original_volume: {volume}\n'
        Path('config.yaml').write_text(config, encoding='utf-8')
        merge.merge_video_audio()
        if volume:
            tail = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', merge.DUB_VIDEO,
                                            '-ss', '2.6', '-t', '0.2', '-f', 'f32le', '-'])
            assert np.max(np.abs(np.frombuffer(tail, dtype='<f4')), initial=0) > 0.005
        pcm = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', merge.DUB_VIDEO,
                                       '-ss', '1', '-t', '1', '-ac', '1', '-ar', '48000', '-f', 'f32le', '-'])
        # One second of audio gives one FFT bin per Hz.
        samples = np.frombuffer(pcm, dtype='<f4')
        assert len(samples) == 48000
        return abs(np.fft.rfft(samples)[[440, 880, 1320]]) / len(samples)

    off, low, high = levels(None), levels(15), levels(30)
    assert off[0] < 0.001 < low[0]
    assert high[0] == pytest.approx(2 * low[0], rel=0.06)
    assert low[2] == pytest.approx(off[2], rel=0.06)
    if separated:
        assert low[1] == pytest.approx(off[1], rel=0.06)
        assert off[1] > 0.001
        music[:1200].export(merge._BACKGROUND_AUDIO_FILE, format='mp3').close()
        assert levels(15)[2] >= low[2] * 0.9
    else:
        assert off[1] < 0.001 < low[1]
        assert high[1] == pytest.approx(2 * low[1], rel=0.06)


def test_reference_audio_uses_raw_track_without_demucs(tmp_path, monkeypatch):
    import pandas as pd
    import soundfile as sf
    from core import _9_refer_audio as references

    if not shutil.which('ffmpeg'):
        pytest.skip('FFmpeg is required')
    raw = tmp_path / 'raw.mp3'
    Sine(440, sample_rate=32000).to_audio_segment(duration=1000).export(raw, format='mp3')
    tasks = tmp_path / 'tasks.xlsx'
    pd.DataFrame([{'number': 1, 'start_time': '00:00:00,000',
                   'end_time': '00:00:00,500'}]).to_excel(tasks, index=False)
    output = tmp_path / 'refers'
    monkeypatch.setattr(references, 'find_spec', lambda name: None)
    monkeypatch.setattr(references, '_RAW_AUDIO_FILE', str(raw))
    monkeypatch.setattr(references, '_8_1_AUDIO_TASK', str(tasks))
    monkeypatch.setattr(references, '_AUDIO_REFERS_DIR', str(output))
    monkeypatch.setattr(references, '_AUDIO_SEGS_DIR', str(tmp_path / 'segs'))

    references.extract_refer_audio_main()

    clip, rate = sf.read(output / '1.wav')
    assert 0.49 <= len(clip) / rate <= 0.51
    assert abs(clip).max() > 0.1


def test_remix_from_completed_video_reuses_dub_and_preserves_last_export(tmp_path, monkeypatch):
    import numpy as np
    from streamlit.testing.v1 import AppTest
    from core import _12_dub_to_vid as merge
    from core.utils.models import _TEXT_DONE_MARKER, _AUDIO_DONE_MARKER

    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is required")
    root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(tmp_path)
    Path("docs").mkdir()
    for name in ("logo.png", "logo.svg"):
        shutil.copy(root / "docs" / name, "docs")
    config = (root / "config.yaml").read_text(encoding="utf-8")
    Path("config.yaml").write_text(config.replace("burn_subtitles: true", "burn_subtitles: false")
                                  .replace("dub_original_volume: 0", ""), encoding="utf-8")
    Path("output/audio").mkdir(parents=True)
    source = Path("output/source.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=160x120:d=2",
                    "-c:v", "mpeg4", str(source)], check=True)
    Sine(440, sample_rate=32000).to_audio_segment(duration=2000, volume=-12).export(
        merge._RAW_AUDIO_FILE, format="mp3").close()
    Sine(1320, sample_rate=16000).to_audio_segment(duration=1400, volume=-18).export(
        merge.DUB_AUDIO, format="mp3").close()
    dub = Path(merge.DUB_AUDIO).read_bytes()
    video = Path(merge.DUB_VIDEO)
    merge.merge_video_audio()
    Path(_TEXT_DONE_MARKER).touch()
    Path(_AUDIO_DONE_MARKER).touch()

    def original_level():
        pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(video), "-t", "1",
                                       "-ac", "1", "-ar", "16000", "-f", "f32le", "-"])
        return abs(np.fft.rfft(np.frombuffer(pcm, dtype="<f4"))[440]) / 16000

    assert original_level() < 0.001
    app = AppTest.from_file(str(root / "st.py"), default_timeout=30).run()
    assert not app.exception
    app.slider[0].set_value(30).run()
    app.button(key="remix_video").click().run()
    runner = app.session_state["_audio_runner"]
    runner._thread.join(timeout=30)
    assert runner.state in ("completed", "idle"), runner.error_msg
    assert original_level() > 0.015
    assert Path(merge.DUB_AUDIO).read_bytes() == dub

    previous = video.read_bytes()
    source.write_bytes(b"invalid video")
    with pytest.raises(subprocess.CalledProcessError):
        merge.merge_video_audio()
    assert video.read_bytes() == previous
    assert Path(_AUDIO_DONE_MARKER).exists()

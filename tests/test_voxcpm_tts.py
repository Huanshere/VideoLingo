import base64
import io
import json
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from pydub.generators import Sine

from core.tts_backend import voxcpm_tts as voxcpm


@pytest.fixture(autouse=True)
def isolate_manual_reference(tmp_path, monkeypatch):
    monkeypatch.setattr(
        voxcpm, "MANUAL_REFERENCE_AUDIO_PATH", tmp_path / "runtime" / "voxcpm" / "reference.wav"
    )


def _event(event_type, **payload):
    return f"data: {json.dumps({'type': event_type, **payload})}"


def _sse_lines(*events):
    lines = []
    for event in events:
        lines.extend([event.encode(), b""])
    return lines


def _wav_bytes():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 160)
    return buffer.getvalue()


def _streamed_wav_bytes():
    wav = bytearray(_wav_bytes())
    wav[4:8] = b"\xff\xff\xff\xff"
    wav[40:44] = b"\xff\xff\xff\xff"
    return bytes(wav)


def test_finalize_streamed_wav_repairs_unknown_lengths():
    normalized = voxcpm._finalize_streamed_wav(_streamed_wav_bytes())
    with wave.open(io.BytesIO(normalized), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 16000
        assert wav.getnframes() == 160


def test_uploaded_reference_audio_is_normalized_and_saved():
    output = voxcpm.save_voxcpm_reference_audio(_wav_bytes())
    assert output == voxcpm.MANUAL_REFERENCE_AUDIO_PATH
    with wave.open(str(output), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 16000
        assert wav.getnframes() > 0


@pytest.mark.parametrize('legacy', [False, True])
def test_voxcpm_assembles_sse_wav_without_reference_audio(tmp_path, legacy):
    response = SimpleNamespace(
        status_code=200,
        iter_lines=lambda: _sse_lines(
            _event("speech.audio.delta", audio=base64.b64encode(_streamed_wav_bytes()).decode()),
            _event("speech.audio.done"),
        ),
        close=Mock(),
    )
    output = tmp_path / "speech.wav"
    settings = {
        "api_key": "test-key",
        "model_id": "VoxCPM2",
        "base_url": "https://api.modelbest.cn/v1/",
        "mode": "default",
    }
    if legacy:
        settings.pop('model_id')
    with patch.object(voxcpm, "load_key_or", return_value=settings), patch.object(
        voxcpm.requests, "post", return_value=response
    ) as post:
        assert voxcpm.voxcpm_tts_for_videolingo("Hello", str(output), 1, None)

    with wave.open(str(output), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 16000
    assert post.call_args.kwargs["json"] == {
        "model": "VoxCPM2",
        "input": "Hello",
        "voice": "default",
        "response_format": "wav",
        "stream": True,
    }
    assert post.call_args.kwargs["headers"]["Accept"] == "text/event-stream"
    response.close.assert_called_once()


def test_voxcpm_sends_reference_and_transcript_for_high_fidelity_clone(tmp_path):
    reference = tmp_path / "reference.wav"
    reference.write_bytes(_wav_bytes())
    task_df = Mock()
    response = SimpleNamespace(status_code=400, text="bad request", close=Mock())
    settings = {
        "api_key": "test-key",
        "model_id": "VoxCPM2",
        "mode": "high_fidelity",
    }
    with patch.object(voxcpm, "load_key_or", return_value=settings), patch.object(
        voxcpm, "_get_reference_context", return_value=(reference, "Original transcript.")
    ), patch.object(voxcpm, "_reference_audio_data_uri", return_value="data:audio/wav;base64,AA=="), patch.object(
        voxcpm.requests, "post", return_value=response
    ) as post:
        with pytest.raises(voxcpm.VoxCPMFatalError, match="400"):
            voxcpm.voxcpm_tts_for_videolingo("Translated", str(tmp_path / "out.wav"), 1, task_df)

    payload = post.call_args.kwargs["json"]
    assert payload["ref_audio"] == "data:audio/wav;base64,AA=="
    assert payload["prompt_audio"] == "data:audio/wav;base64,AA=="
    assert payload["prompt_text"] == "Original transcript."


def test_voxcpm_uses_uploaded_reference_and_manual_transcript(tmp_path):
    voxcpm.MANUAL_REFERENCE_AUDIO_PATH.parent.mkdir(parents=True)
    voxcpm.MANUAL_REFERENCE_AUDIO_PATH.write_bytes(_wav_bytes())
    response = SimpleNamespace(status_code=400, text="bad request", close=Mock())
    settings = {
        "api_key": "test-key",
        "model_id": "VoxCPM2",
        "mode": "high_fidelity",
        "prompt_text": "Exact uploaded transcript.",
    }
    with patch.object(voxcpm, "load_key_or", return_value=settings), patch.object(
        voxcpm, "_get_reference_context", side_effect=AssertionError("automatic reference used")
    ), patch.object(
        voxcpm, "_reference_audio_data_uri", return_value="data:audio/wav;base64,AA=="
    ), patch.object(voxcpm.requests, "post", return_value=response) as post:
        with pytest.raises(voxcpm.VoxCPMFatalError, match="400"):
            voxcpm.voxcpm_tts_for_videolingo("Translated", str(tmp_path / "out.wav"), 1, None)

    payload = post.call_args.kwargs["json"]
    assert payload["ref_audio"] == "data:audio/wav;base64,AA=="
    assert payload["prompt_audio"] == "data:audio/wav;base64,AA=="
    assert payload["prompt_text"] == "Exact uploaded transcript."


def test_voxcpm_uploaded_high_fidelity_reference_requires_transcript(tmp_path):
    voxcpm.MANUAL_REFERENCE_AUDIO_PATH.parent.mkdir(parents=True)
    voxcpm.MANUAL_REFERENCE_AUDIO_PATH.write_bytes(_wav_bytes())
    settings = {
        "api_key": "test-key",
        "model_id": "VoxCPM2",
        "mode": "high_fidelity",
        "prompt_text": "   ",
    }
    with patch.object(voxcpm, "load_key_or", return_value=settings), patch.object(
        voxcpm.requests, "post"
    ) as post:
        with pytest.raises(voxcpm.VoxCPMFatalError, match="exact transcript"):
            voxcpm.voxcpm_tts_for_videolingo("Translated", str(tmp_path / "out.wav"), 1, None)
    post.assert_not_called()


def test_voxcpm_voice_clone_sends_reference_without_transcript(tmp_path):
    reference = tmp_path / "reference.wav"
    reference.write_bytes(_wav_bytes())
    response = SimpleNamespace(status_code=400, text="bad request", close=Mock())
    settings = {"api_key": "test-key", "model_id": "VoxCPM2", "mode": "clone"}
    with patch.object(voxcpm, "load_key_or", return_value=settings), patch.object(
        voxcpm, "_get_reference_context", return_value=(reference, "")
    ), patch.object(
        voxcpm, "_reference_audio_data_uri", return_value="data:audio/wav;base64,AA=="
    ), patch.object(voxcpm.requests, "post", return_value=response) as post:
        with pytest.raises(voxcpm.VoxCPMFatalError, match="400"):
            voxcpm.voxcpm_tts_for_videolingo("Translated", str(tmp_path / "out.wav"), 1, None)

    payload = post.call_args.kwargs["json"]
    assert payload["ref_audio"] == "data:audio/wav;base64,AA=="
    assert "prompt_audio" not in payload
    assert "prompt_text" not in payload


def test_voxcpm_voice_clone_prefers_uploaded_reference(tmp_path):
    voxcpm.MANUAL_REFERENCE_AUDIO_PATH.parent.mkdir(parents=True)
    voxcpm.MANUAL_REFERENCE_AUDIO_PATH.write_bytes(_wav_bytes())
    response = SimpleNamespace(status_code=400, text="bad request", close=Mock())
    settings = {"api_key": "test-key", "model_id": "VoxCPM2", "mode": "clone"}
    with patch.object(voxcpm, "load_key_or", return_value=settings), patch.object(
        voxcpm, "_get_reference_context", side_effect=AssertionError("automatic reference used")
    ), patch.object(
        voxcpm, "_reference_audio_data_uri", return_value="data:audio/wav;base64,AA=="
    ), patch.object(voxcpm.requests, "post", return_value=response) as post:
        with pytest.raises(voxcpm.VoxCPMFatalError, match="400"):
            voxcpm.voxcpm_tts_for_videolingo("Translated", str(tmp_path / "out.wav"), 1, None)

    payload = post.call_args.kwargs["json"]
    assert payload["ref_audio"] == "data:audio/wav;base64,AA=="
    assert "prompt_audio" not in payload
    assert "prompt_text" not in payload


def test_voxcpm_rejects_invalid_sse_audio(tmp_path):
    response = SimpleNamespace(
        status_code=200,
        iter_lines=lambda: _sse_lines(_event("speech.audio.delta", audio="not base64")),
        close=Mock(),
    )
    settings = {"api_key": "test-key", "model_id": "VoxCPM2", "mode": "default"}
    with patch.object(voxcpm, "load_key_or", return_value=settings), patch.object(
        voxcpm.requests, "post", return_value=response
    ):
        with pytest.raises(voxcpm.VoxCPMFatalError, match="Base64"):
            voxcpm.voxcpm_tts_for_videolingo("Hello", str(tmp_path / "out.wav"), 1, None)


def test_voxcpm_rejects_stream_without_done_event(tmp_path):
    response = SimpleNamespace(
        status_code=200,
        iter_lines=lambda: _sse_lines(
            _event("speech.audio.delta", audio=base64.b64encode(_streamed_wav_bytes()).decode())
        ),
        close=Mock(),
    )
    settings = {"api_key": "test-key", "model_id": "VoxCPM2", "mode": "default"}
    with patch.object(voxcpm, "load_key_or", return_value=settings), patch.object(
        voxcpm.requests, "post", return_value=response
    ):
        with pytest.raises(voxcpm.VoxCPMFatalError, match="speech.audio.done"):
            voxcpm.voxcpm_tts_for_videolingo("Hello", str(tmp_path / "out.wav"), 1, None)


def test_voxcpm_rejects_oversized_audio_response(tmp_path):
    oversized = b"x" * 32
    response = SimpleNamespace(
        status_code=200,
        iter_lines=lambda: _sse_lines(
            _event("speech.audio.delta", audio=base64.b64encode(oversized).decode()),
            _event("speech.audio.done"),
        ),
        close=Mock(),
    )
    settings = {"api_key": "test-key", "model_id": "VoxCPM2", "mode": "default"}
    with patch.object(voxcpm, "MAX_RESPONSE_AUDIO_BYTES", 16), patch.object(
        voxcpm, "load_key_or", return_value=settings
    ), patch.object(voxcpm.requests, "post", return_value=response):
        with pytest.raises(voxcpm.VoxCPMFatalError, match="100 MiB"):
            voxcpm.voxcpm_tts_for_videolingo("Hello", str(tmp_path / "out.wav"), 1, None)


def test_sse_errors_are_read_as_utf8_without_a_charset_header():
    response = voxcpm.requests.Response()
    response.headers["Content-Type"] = "text/event-stream"
    response.encoding = "ISO-8859-1"  # what requests assumes for this header
    response.raw = io.BytesIO('data: {"type": "error", "error": "账户余额不足"}\n\n'.encode())
    assert list(voxcpm._iter_sse_events(response)) == [{"type": "error", "error": "账户余额不足"}]


def test_stop_ends_a_running_stream(monkeypatch):
    from core.task_runner import StopTask

    monkeypatch.setattr(voxcpm, "check_cancel", Mock(side_effect=[None, None, StopTask()]))
    response = SimpleNamespace(iter_lines=lambda: _sse_lines(*[_event("speech.audio.delta", audio="AA==")] * 3))
    events = voxcpm._iter_sse_events(response)
    assert next(events)["type"] == "speech.audio.delta"
    with pytest.raises(StopTask):
        next(events)


def test_stop_is_not_retried_as_a_failed_line(tmp_path, monkeypatch):
    from core.task_runner import StopTask
    from core.tts_backend import tts_main

    speak = Mock(side_effect=StopTask())
    monkeypatch.setattr(tts_main, "load_key", lambda key: "voxcpm")
    monkeypatch.setattr(tts_main, "voxcpm_tts_for_videolingo", speak)
    with pytest.raises(StopTask):
        tts_main.tts_main("Hello there", str(tmp_path / "out.wav"), 1, None)
    speak.assert_called_once()


def test_voxcpm_does_not_retry_authentication_errors(tmp_path):
    response = SimpleNamespace(status_code=401, text="invalid key", close=Mock())
    post = Mock(return_value=response)
    settings = {"api_key": "bad-key", "model_id": "VoxCPM2", "mode": "default"}
    with patch.object(voxcpm, "load_key_or", return_value=settings), patch.object(
        voxcpm.requests, "post", post
    ):
        with pytest.raises(voxcpm.VoxCPMFatalError, match="401"):
            voxcpm.voxcpm_tts_for_videolingo("Hello", str(tmp_path / "out.wav"), 1, None)
    post.assert_called_once()


def test_config_has_no_live_voxcpm_credentials_or_transcript():
    from ruamel.yaml import YAML

    config = YAML().load((Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8"))
    assert config["voxcpm"]["api_key"] == ""
    assert config["voxcpm"]["model_id"] == "VoxCPM2"
    assert config["voxcpm"]["mode"] in voxcpm.VOXCPM_MODES
    assert config["voxcpm"]["prompt_text"] == ""


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({"mode": "default"}, "default"),
        ({"mode": "clone"}, "clone"),
        ({"mode": "high_fidelity"}, "high_fidelity"),
        ({"high_fidelity": True}, "high_fidelity"),
        ({"high_fidelity": False}, "default"),
        ({}, "clone"),
    ],
)
def test_voxcpm_mode_resolution(settings, expected):
    assert voxcpm._resolve_mode(settings) == expected


def test_reference_context_skips_missing_transcript(tmp_path, monkeypatch):
    import pandas as pd

    reference = tmp_path / "output" / "audio" / "refers" / "1.wav"
    reference.parent.mkdir(parents=True)
    reference.write_bytes(_wav_bytes())
    task_df = pd.DataFrame([{"number": 1, "origin": float("nan")}])
    monkeypatch.chdir(tmp_path)
    assert voxcpm._get_reference_context(1, task_df) is None


def test_reference_context_prefers_current_segment_after_extraction(tmp_path, monkeypatch):
    import pandas as pd
    from core import _9_refer_audio

    refers = tmp_path / "output" / "audio" / "refers"
    task_df = pd.DataFrame(
        [
            {"number": 1, "origin": "First transcript."},
            {"number": 2, "origin": "Current transcript."},
        ]
    )

    def extract():
        refers.mkdir(parents=True)
        (refers / "1.wav").write_bytes(_wav_bytes())
        Sine(880).to_audio_segment(duration=500).export(refers / "2.wav", format="wav").close()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_9_refer_audio, "extract_refer_audio_main", extract)
    path, text = voxcpm._get_reference_context(2, task_df)
    assert path.name == "2.wav"
    assert text == "Current transcript."


@pytest.mark.parametrize("mode", ["clone", "high_fidelity"])
@pytest.mark.parametrize("failure", ["missing", "silent", "broken", "overlap", "no_transcript"])
def test_automatic_reference_is_always_from_the_target_voice(tmp_path, monkeypatch, mode, failure):
    import pandas as pd
    from core import _9_refer_audio

    monkeypatch.chdir(tmp_path)
    folder = Path("output/audio/refers")
    folder.mkdir(parents=True)
    for n, freq in [(1, 440), (2, 600), (3, 880)]:
        Sine(freq, sample_rate=16000).to_audio_segment(duration=500).export(folder / f"{n}.wav", format="wav").close()
    target = folder / "2.wav"
    if failure == "missing":
        target.unlink()
    elif failure == "silent":
        target.write_bytes(_wav_bytes())
    elif failure == "broken":
        target.write_bytes(b"broken")
    monkeypatch.setattr(_9_refer_audio, "extract_refer_audio_main", lambda: None)
    tasks = pd.DataFrame({"number": [1, 2, 3], "speaker_id": ["Alice", "Bob", "Bob"],
                          "reference_clean": [True, failure != "overlap", True],
                          "origin": ["Alice.", "" if failure == "no_transcript" else "Bob.", "Bob again."]})
    settings = {"api_key": "offline", "mode": mode}
    monkeypatch.setattr(voxcpm, "load_key_or", lambda *args: settings)
    sent = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        return SimpleNamespace(status_code=200, close=lambda: None, iter_lines=lambda: _sse_lines(
            _event("speech.audio.delta", audio=base64.b64encode(_streamed_wav_bytes()).decode()),
            _event("speech.audio.done")))

    monkeypatch.setattr(voxcpm.requests, "post", post)
    voxcpm.voxcpm_tts_for_videolingo("Translated", "line.wav", 2, tasks)
    expected = 2 if failure == "no_transcript" and mode == "clone" else 3
    assert sent[-1]["ref_audio"] == voxcpm._reference_audio_data_uri(folder / f"{expected}.wav")
    if mode == "high_fidelity":
        assert sent[-1]["prompt_text"] == "Bob again."
        assert sent[-1]["prompt_audio"] == sent[-1]["ref_audio"]
    else:
        assert "prompt_audio" not in sent[-1]
    # No clean clip left for Bob. Never borrow 1.wav, even without speaker metadata.
    target.unlink(missing_ok=True)
    (folder / "3.wav").unlink()
    for df in [tasks, tasks.drop(columns=["speaker_id", "reference_clean"]), tasks.assign(speaker_id=None)]:
        voxcpm.voxcpm_tts_for_videolingo("Fallback", "fallback.wav", 2, df)
        assert not {"ref_audio", "prompt_text", "prompt_audio"}.intersection(sent[-1])
    voxcpm.voxcpm_tts_for_videolingo("Next", "next.wav", 1, tasks)
    assert sent[-1]["ref_audio"] == voxcpm._reference_audio_data_uri(folder / "1.wav")
    assert len(sent) == 5


@pytest.mark.parametrize("mode, manual, labelled", [
    ("clone", False, True), ("high_fidelity", False, True),
    ("default", False, False), ("clone", True, False),
])
def test_only_automatic_cloning_preserves_short_speaker_turns(mode, manual, labelled, monkeypatch, tmp_path):
    import pandas as pd
    from core import _8_1_audio_task as tasks
    from core.utils import dub_speakers

    words = tmp_path / "words.xlsx"
    pd.DataFrame({"start": [0, .4], "end": [.4, 1], "speaker_id": ["A", "B"]}).to_excel(words, index=False)
    monkeypatch.setattr(dub_speakers, "_2_CLEANED_CHUNKS", words)
    if manual:
        voxcpm.MANUAL_REFERENCE_AUDIO_PATH.parent.mkdir(parents=True)
        voxcpm.MANUAL_REFERENCE_AUDIO_PATH.write_bytes(_wav_bytes())
    cue = tmp_path / "example.srt"
    cue.write_text("1\n00:00:00,000 --> 00:00:00,400\nHello\n\n2\n00:00:00,400 --> 00:00:01,000\nHi\n")
    monkeypatch.setattr(tasks, "TRANS_SUBS_FOR_AUDIO_FILE", cue)
    monkeypatch.setattr(tasks, "SRC_SUBS_FOR_AUDIO_FILE", cue)
    monkeypatch.setattr(tasks, "load_key", {"tts_method": "voxcpm", "min_subtitle_duration": 1}.get)
    monkeypatch.setattr(tasks, "load_key_or", lambda key, default: {"mode": mode})
    result = tasks.process_srt()
    if labelled:
        assert result.speaker_id.tolist() == ["A", "B"]
    else:
        assert "speaker_id" not in result and len(result) == 1

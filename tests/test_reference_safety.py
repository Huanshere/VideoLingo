from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock
import pandas as pd
import soundfile as sf
import pytest

from core.tts_backend import sf_cosyvoice2 as cosy, sf_fishtts as fish
from core.task_runner import StopTask


def tasks():
    return pd.DataFrame({"number": [1, 2, 3], "origin": ["First", "Missing", "Third"],
                         "speaker_id": ["A", "B", "B"], "reference_clean": [True, True, True],
                         "duration": [1., 1., 1.]})


def test_cosyvoice_only_uses_clean_same_speaker_audio_and_matching_text(tmp_path, monkeypatch):
    monkeypatch.setattr(cosy, "_AUDIO_REFERS_DIR", str(tmp_path))
    monkeypatch.setattr(cosy, "_8_1_AUDIO_TASK", str(tmp_path / "absent.xlsx"))
    for n in (1, 3):
        sf.write(tmp_path / f"{n}.wav", [n * .2] * 16000, 16000)
    df = tasks()
    assert cosy._reference(2, df) == cosy.prepare_reference(tmp_path / "3.wav", "Third")
    assert cosy._reference(2, df.drop(columns="speaker_id")) is None
    df.loc[2, "reference_clean"] = False
    assert cosy._reference(2, df) is None


def test_cosyvoice_preset_has_no_reference_or_hidden_retries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = Mock()
    monkeypatch.setattr(cosy, "OpenAI", client)
    monkeypatch.setattr(cosy, "load_key", lambda k: "fake")
    request = client.return_value.audio.speech.with_streaming_response.create
    request.side_effect = StopTask()
    with pytest.raises(StopTask):
        cosy.cosyvoice_tts_for_videolingo("test", "out.wav", 2, tasks())
    assert client.call_args.kwargs["max_retries"] == 0
    assert request.call_args.kwargs["voice"].endswith(":alex")
    assert "extra_body" not in request.call_args.kwargs


def test_custom_voice_reuses_identical_audio_only(tmp_path, monkeypatch):
    monkeypatch.setattr(fish, "_AUDIO_REFERS_DIR", str(tmp_path))
    settings = {"api_key": "test"}
    monkeypatch.setattr(fish, "load_key", lambda key: settings)
    monkeypatch.setattr(fish, "save_settings", lambda d: settings.update({k.split(".")[-1]: v for k,v in d.items()}))
    monkeypatch.setattr(fish, "merge_audio", lambda files, out: True)
    monkeypatch.setattr(fish, "create_custom_voice", Mock(side_effect=["first", "second", "third"]))
    df = tasks().iloc[:1].copy()
    path = tmp_path / "1.wav"
    sf.write(path, [0.1] * 16000, 16000)
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(fish._custom_voice, [df] * 8)) == ["first"] * 8
    sf.write(path, [0.2] * 16000, 16000)
    assert fish._custom_voice(df) == "second"
    df.loc[0, "origin"] = "Corrected"
    assert fish._custom_voice(df) == "third"

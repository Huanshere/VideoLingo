"""Offline checks for the Qwen3-ASR + ForcedAligner backend (no model downloads, no inference)."""
import subprocess
import sys
import types
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from core.asr_backend import qwen_asr_local as qwen
from core.asr_backend import transcription_cache as cache


def words(text, tokens, offset=0.0):
    items = [(token, i, i + 0.5) for i, token in enumerate(tokens)]
    return [w["word"] for w in qwen.attach_words(text, items, offset)]


# ------------------------------------------------------------------
# attach_words: aligner tokens have punctuation stripped; words must get it back
# ------------------------------------------------------------------

@pytest.mark.parametrize("text,tokens,expected", [
    ("Hello, world.", ["Hello", "world"], ["Hello,", "world."]),
    ("你好，世界。", ["你", "好", "世", "界"], ["你", "好，", "世", "界。"]),
    ("我用Python写代码。", ["我", "用", "Python", "写", "代", "码"], ["我", "用", "Python", "写", "代", "码。"]),
    ("The U.S., at 3.5 percent.", ["The", "US", "at", "35", "percent"], ["The", "U.S.,", "at", "3.5", "percent."]),
    ("Don't stop!", ["Don't", "stop"], ["Don't", "stop!"]),
    ('"Hi," she said.', ["Hi", "she", "said"], ['"Hi,"', "she", "said."]),
    ("Really ?", ["Really"], ["Really?"]),
])
def test_attach_words_restores_punctuation(text, tokens, expected):
    assert words(text, tokens) == expected


def test_attach_words_keeps_tokens_joinable_with_spacy_splitting():
    text = "Hello, world. This is Qwen."
    assert " ".join(words(text, ["Hello", "world", "This", "is", "Qwen"])) == text


def test_long_surface_falls_back_to_bare_token():
    token = "a" * 29
    assert words(token + "!!!", [token]) == [token]


def test_unmatched_token_is_kept_without_consuming_transcript():
    assert words("Hello, world.", ["Hello", "zzz", "world"]) == ["Hello,", "zzz", "world."]


def test_empty_tokens_are_skipped():
    assert words("Hi there", ["", "Hi", "there"]) == ["Hi", "there"]


def test_timestamps_offset_clamped_and_monotonic_per_word():
    result = qwen.attach_words("a b", [("a", -0.2, 0.4), ("b", 1.0, 0.8)], offset=10)
    assert result == [{"word": "a", "start": 10.0, "end": 10.4}, {"word": "b", "start": 11.0, "end": 11.0}]


# ------------------------------------------------------------------
# split_windows
# ------------------------------------------------------------------

def test_short_audio_is_one_window():
    assert qwen.split_windows(np.zeros(16000 * 5, dtype=np.float32)) == [(0, 16000 * 5)]
    assert qwen.split_windows(np.zeros(0, dtype=np.float32)) == [(0, 0)]


def test_exact_window_length_is_not_split():
    sr = 100
    assert qwen.split_windows(np.ones(180 * sr, dtype=np.float32), sr=sr) == [(0, 180 * sr)]


def test_long_audio_windows_are_contiguous_bounded_and_cut_at_silence():
    sr = 100  # small rate keeps the test fast; the algorithm is rate independent
    rng = np.random.default_rng(0)
    wav = rng.uniform(0.2, 1.0, 500 * sr).astype(np.float32)
    wav[170 * sr:171 * sr] = 0  # quiet spot inside the first window's search range
    windows = qwen.split_windows(wav, sr=sr)
    assert windows[0][0] == 0 and windows[-1][1] == len(wav)
    assert all(a[1] == b[0] for a, b in zip(windows, windows[1:]))
    assert all(0 < end - start <= 180 * sr for start, end in windows)
    assert 170 * sr <= windows[0][1] <= 171 * sr
    for start, end in windows[:-1]:
        assert end >= start + (180 - 30) * sr


# ------------------------------------------------------------------
# Language mapping
# ------------------------------------------------------------------

def test_language_mapping():
    assert qwen.qwen_language("auto") is None and qwen.qwen_language(None) is None
    assert qwen.qwen_language("zh") == "Chinese" and qwen.qwen_language("ja") == "Japanese"
    with pytest.raises(ValueError, match="does not support"):
        qwen.qwen_language("xx")
    assert qwen.iso_language("Chinese,English") == "zh"
    assert qwen.iso_language("cantonese") == "zh"
    assert qwen.iso_language(" english ") == "en"
    assert qwen.iso_language("") is None and qwen.iso_language(None) is None
    assert qwen.iso_language("Klingon") is None


def test_language_table_matches_qwen_supported_languages():
    # qwen_asr.inference.utils.SUPPORTED_LANGUAGES (qwen-asr 0.0.6)
    supported = {"Chinese", "English", "Cantonese", "Arabic", "German", "French", "Spanish", "Portuguese",
                 "Indonesian", "Italian", "Korean", "Russian", "Thai", "Vietnamese", "Japanese", "Turkish",
                 "Hindi", "Malay", "Dutch", "Swedish", "Danish", "Finnish", "Polish", "Czech", "Filipino",
                 "Persian", "Greek", "Romanian", "Hungarian", "Macedonian"}
    assert set(qwen.ISO_TO_QWEN.values()) == supported
    # Every recognition language offered in the sidebar must be accepted.
    for code in ("en", "zh", "es", "ru", "fr", "de", "it", "ja"):
        assert qwen.qwen_language(code) in supported


# ------------------------------------------------------------------
# Engine / model selection
# ------------------------------------------------------------------

@pytest.fixture
def platform_env(monkeypatch):
    def configure(apple, installed):
        monkeypatch.setattr(qwen, "_apple_silicon", lambda: apple)
        monkeypatch.setattr(qwen, "_installed", lambda module: module in installed)
    return configure


@pytest.mark.parametrize("apple,installed,requested,expected", [
    (True, {"mlx_audio"}, "auto", "mlx"),
    (True, {"mlx_audio", "qwen_asr"}, "auto", "mlx"),
    (True, {"qwen_asr"}, "auto", "transformers"),
    (False, {"qwen_asr"}, "auto", "transformers"),
    (False, {"qwen_asr", "mlx_audio"}, "AUTO", "transformers"),
    (True, {"mlx_audio", "qwen_asr"}, "transformers", "transformers"),
    (True, {"mlx_audio"}, "mlx", "mlx"),
])
def test_resolve_engine(platform_env, apple, installed, requested, expected):
    platform_env(apple, installed)
    assert qwen.resolve_engine(requested) == expected


@pytest.mark.parametrize("apple,installed,requested,package", [
    (False, set(), "auto", "qwen-asr"),
    # Apple Silicon requirements install mlx-audio; never tell a Mac user to install qwen-asr.
    (True, set(), "auto", "mlx-audio"),
    (True, {"mlx_audio"}, "transformers", "qwen-asr"),
    (False, {"qwen_asr"}, "mlx", "mlx-audio"),
])
def test_missing_engine_package_explains_fix(platform_env, apple, installed, requested, package):
    platform_env(apple, installed)
    with pytest.raises(ImportError, match=package) as error:
        qwen.resolve_engine(requested)
    message = str(error.value)
    assert "installer.py" in message
    assert "whisperx-manual.en-US.md" in message
    assert "--local-whisperx" not in message
    assert "optional" not in message.lower()


def test_invalid_engine_and_model_size(platform_env):
    platform_env(False, {"qwen_asr"})
    with pytest.raises(ValueError, match="qwen_engine"):
        qwen.resolve_engine("vllm")
    assert qwen.model_size("1.7B") == "1.7b" and qwen.model_size("0.6b") == "0.6b"
    with pytest.raises(ValueError, match="qwen_model"):
        qwen.model_size("4b")


def test_configured_defaults_are_used(monkeypatch, platform_env):
    platform_env(False, {"qwen_asr"})
    monkeypatch.setattr(qwen, "load_key_or", lambda key, default: default)
    assert qwen.model_size() == "1.7b"
    assert qwen.resolve_engine() == "transformers"


def test_model_source_prefers_complete_local_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(qwen, "load_key", lambda key: str(tmp_path))
    monkeypatch.setattr(qwen, "fetch_model", lambda repo_id, revision: "cache:" + repo_id)
    assert qwen._model_source("Qwen/Qwen3-ASR-1.7B") == "cache:Qwen/Qwen3-ASR-1.7B"
    (tmp_path / "Qwen3-ASR-1.7B").mkdir()
    assert qwen._model_source("Qwen/Qwen3-ASR-1.7B") == "cache:Qwen/Qwen3-ASR-1.7B"
    (tmp_path / "Qwen3-ASR-1.7B" / "config.json").write_text("{}")
    assert qwen._model_source("Qwen/Qwen3-ASR-1.7B") == str((tmp_path / "Qwen3-ASR-1.7B").resolve())


def test_model_table():
    assert set(qwen.MODELS["mlx"]) == {"1.7b", "0.6b", "aligner"}
    assert set(qwen.MODELS["transformers"]) == {"1.7b", "0.6b", qwen.FOURIER_MODEL, "aligner"}
    assert set(qwen.MODELS["audiocpp"]) == {"1.7b", "0.6b", qwen.FOURIER_MODEL, "aligner"}
    assert qwen.MODELS["transformers"][qwen.FOURIER_MODEL] == "oruk/oruk-fourier-2b"
    assert qwen.MODELS["audiocpp"][qwen.FOURIER_MODEL] == "Oruk-Fourier-2B"
    assert len(qwen.FOURIER_HF_REVISION) == 40
    assert all(ch in "0123456789abcdef" for ch in qwen.FOURIER_HF_REVISION)
    assert qwen.NATIVE_TRANSFORMERS_ALIGNER == "Qwen/Qwen3-ForcedAligner-0.6B-hf"
    for engine, models in qwen.MODELS.items():
        assert "ForcedAligner-0.6B" in models["aligner"]
        assert all(("8bit" in repo) == (engine == "mlx") for repo in models.values())


# ------------------------------------------------------------------
# transcribe_audio with the engines mocked out
# ------------------------------------------------------------------

SR = qwen.SAMPLE_RATE


RAW_BASE, VOCAL_BASE = 0.0, 1000.0  # sample value = seconds (+ base): fakes can tell where a clip starts


def ramp(seconds, base):
    return (base + np.arange(int(seconds * SR), dtype=np.float64) / SR).astype(np.float32)


@pytest.fixture
def pipeline(monkeypatch):
    """Mock config, audio decoding and both engines.

    state["asr"](start_s, end_s, language) plays the model for a clip of the raw ramp;
    state["calls"]["asr"] records (start_s, seconds, language) for every ASR call.
    """
    state = {"language": "en", "asr": None, "calls": {"asr": []}}
    # A rising ramp puts the lowest energy at the start of each cut search range: windows 0-150 s, 150-200 s.
    audio = state["audio"] = {"raw.wav": ramp(200, RAW_BASE), "vocal.mp3": ramp(200, VOCAL_BASE)}

    monkeypatch.setattr(qwen, "resolve_engine", lambda requested=None: "transformers")
    monkeypatch.setattr(qwen, "model_size", lambda requested=None: "0.6b")
    monkeypatch.setattr(qwen, "load_key", lambda key: {"whisper.language": state["language"]}[key])
    monkeypatch.setattr(qwen, "load_audio_segment", lambda path, start, end: audio[path])
    monkeypatch.setattr(qwen, "trim_speech_windows", lambda raw, windows: windows)

    @contextmanager
    def session(engine, repo_id):
        state["calls"]["session"] = (engine, repo_id)

        def run(clip, language, max_tokens=None):
            begin = round(float(clip[0]) - RAW_BASE, 2)
            state["calls"]["asr"].append((begin, len(clip) / SR, language))
            state["calls"].setdefault("tokens", []).append((language, len(clip) / SR, max_tokens))
            return state["asr"](begin, begin + len(clip) / SR, language)
        yield run

    def align(engine, repo_id, jobs):
        state["calls"]["align"] = (engine, repo_id, [(round(float(c[0]), 2), text, lang) for c, text, lang in jobs])
        state["calls"]["align_lengths"] = [len(c) for c, _, _ in jobs]
        return [[(tok, 0.5 + i, 1.0 + i) for i, tok in enumerate(text.rstrip(".").replace(",", "").split())]
                for _, text, _ in jobs]

    monkeypatch.setattr(qwen, "asr_session", session)
    monkeypatch.setattr(qwen, "_align", align)
    return state


def window_calls(state):
    return [call for call in state["calls"]["asr"] if call[2] is not None]


ZH = "我们今天开一个meeting，然后presentation要准备好，客户那边说要double check一下细节。"


def test_transcribe_audio_structure_offsets_and_cache_validity(pipeline):
    pipeline["asr"] = lambda a, b, language: (language, "Hello, world." if a < 1 else "Bye now.")
    result = qwen.transcribe_audio("raw.wav", "vocal.mp3", 60, 260)

    assert pipeline["calls"]["session"] == ("transformers", "Qwen/Qwen3-ASR-0.6B")
    calls = window_calls(pipeline)
    # Forced language: one call per window with the language (no retry).
    assert [language for *_, language in calls] == ["English", "English"]
    lengths = [seconds for _, seconds, _ in calls]
    assert sum(lengths) == pytest.approx(200) and max(lengths) <= 180
    engine, repo, jobs = pipeline["calls"]["align"]
    assert repo == "Qwen/Qwen3-ForcedAligner-0.6B"
    # Alignment runs on the vocal track (same sample indices) with the forced language.
    assert [(c, lang) for c, _, lang in jobs] == [(VOCAL_BASE, "English"), (VOCAL_BASE + calls[1][0], "English")]

    assert result["language"] == "en"
    first, second = result["segments"]
    assert first["text"] == "Hello, world." and [w["word"] for w in first["words"]] == ["Hello,", "world."]
    assert first["words"][0] == {"word": "Hello,", "start": 60.5, "end": 61.0}
    assert second["words"][0]["start"] == pytest.approx(60 + calls[1][0] + 0.5, abs=1e-3)
    assert first["start"] == first["words"][0]["start"] and second["end"] == second["words"][-1]["end"]
    assert cache.valid_result(result)


def code_switched(a, b, language):
    """1.7B on the Mini: an opening clip is heard as English and loops; forcing Chinese works."""
    if language is None:
        return ("English", "Yeah, yeah, yeah.") if a < 30 else ("Chinese,English", ZH)
    if language == "English":
        return "English", "Yeah, yeah. " * 500
    return language, ZH * max(1, int((b - a) // 10))


def test_speech_trim_offsets_match_raw_and_vocal_tracks(pipeline, monkeypatch):
    pipeline["asr"] = lambda a, b, language: (language, "Hello, world.")
    monkeypatch.setattr(qwen, "trim_speech_windows", lambda *_: [(4 * SR, 100 * SR)])
    result = qwen.transcribe_audio("raw.wav", "vocal.mp3", 60, 260)
    assert window_calls(pipeline) == [(4.0, 96.0, "English")]
    assert pipeline["calls"]["align"][2] == [(VOCAL_BASE + 4, "Hello, world.", "English")]
    assert pipeline["calls"]["align_lengths"] == [96 * SR]
    assert result["segments"][0]["words"][0] == {"word": "Hello,", "start": 64.5, "end": 65.0}


def test_auto_probes_vote_then_force_the_language(pipeline):
    pipeline["language"] = "auto"
    pipeline["asr"] = code_switched
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    probes = [call for call in pipeline["calls"]["asr"] if call[2] is None]
    # 150 s window: 3 probes of 20 s spread over it; 50 s window: 2 probes.
    assert [a for a, _, _ in probes[:3]] == pytest.approx([15, 65, 115], abs=0.1)
    assert len(probes) == 5 and all(s == 20 for _, s, _ in probes)
    # One misleading English probe is outvoted; each window is transcribed with Chinese forced.
    assert [language for *_, language in window_calls(pipeline)] == ["Chinese", "Chinese"]
    assert result["language"] == "zh"
    assert [lang for *_, lang in pipeline["calls"]["align"][2]] == ["Chinese", "Chinese"]


def test_degenerate_window_is_retried_in_shorter_windows(pipeline):
    pipeline["language"] = "zh"

    def asr(a, b, language):
        if b - a > 60:
            return language, "谢谢大家。" * 300  # loops on the long window
        return language, ZH
    pipeline["asr"] = asr
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    first_window = [(a, s) for a, s, _ in window_calls(pipeline) if a < 150]
    assert first_window[0][1] == pytest.approx(150, abs=0.1)  # the long attempt
    retries = [s for _, s in first_window[1:]]
    assert len(retries) >= 3 and max(retries) <= qwen.RETRY_WINDOW_SECONDS and sum(retries) == pytest.approx(150, abs=0.1)
    assert all(segment["text"] == ZH for segment in result["segments"])
    assert len(result["segments"]) == len(retries) + 1  # the 50 s window was fine on its own


@pytest.mark.parametrize("seconds", [40, qwen.RETRY_WINDOW_SECONDS])
def test_degenerate_short_window_retries_cover_the_clip(pipeline, seconds):
    pipeline["language"] = "zh"
    pipeline["audio"]["raw.wav"] = ramp(seconds, RAW_BASE)

    def asr(start, end, language):
        if language and end - start == seconds:
            return language, "谢谢大家。" * 300
        return "Chinese", ZH

    pipeline["asr"] = asr
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, seconds)
    original, first, second = window_calls(pipeline)
    assert original == (0, seconds, "Chinese")
    assert 0 < first[1] < seconds
    assert second[0] == pytest.approx(first[1], abs=0.01)
    assert first[1] + second[1] == pytest.approx(seconds)
    assert [segment["text"] for segment in result["segments"]] == [ZH, ZH]


@pytest.mark.parametrize("language", ["auto", "en"])
def test_none_on_long_speech_retries_in_at_most_30_seconds(pipeline, language):
    pipeline["language"] = language
    pipeline["audio"]["raw.wav"] = ramp(68.7, RAW_BASE)
    speech = "Here is a sentence that the model can hear on a shorter clip."
    pipeline["asr"] = lambda a, b, lang: ("English", "None." if b - a > 30 else speech)

    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 68.7)
    original, *retries = window_calls(pipeline)
    assert original[1] == pytest.approx(68.7)
    assert max(s for _, s, _ in retries) <= 30
    assert sum(s for _, s, _ in retries) == pytest.approx(68.7)
    assert [seg["text"] for seg in result["segments"]] == [speech] * len(retries)


@pytest.mark.parametrize("answer", ["None.", "", "Hello."])
def test_other_retry_pieces_cannot_hide_missing_speech(pipeline, answer):
    pipeline["audio"]["raw.wav"] = ramp(68.7, RAW_BASE)

    def asr(a, b, language):
        if language and a == 0:
            return language, answer
        return "English", "The rest of the transcript is long enough to mask the missing first part. " * 2

    pipeline["asr"] = asr
    with pytest.raises(ValueError, match="still degenerate after retrying"):
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 68.7)
    assert "align" not in pipeline["calls"]


@pytest.mark.parametrize("answer", ["None.", ""])
def test_short_answer_or_silence_in_a_retry_is_valid(pipeline, answer):
    pipeline["audio"]["raw.wav"] = ramp(68.7, RAW_BASE)

    def asr(a, b, language):
        if b - a > 30:
            return "English", "None."
        return "English", answer if a < 20 else "The rest of this clip contains a whole sentence."

    pipeline["asr"] = asr
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 68.7)
    assert (result["segments"][0]["text"] == "None.") == bool(answer)


def test_still_degenerate_after_retry_fails_loudly(pipeline):
    pipeline["language"] = "zh"
    pipeline["asr"] = lambda a, b, language: (language, "谢谢大家。" * 300)
    with pytest.raises(ValueError, match=r"0\.0-150\.\d+s is still degenerate.*recognition language"):
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)


def test_too_little_text_compared_with_probes_fails_loudly(pipeline):
    # The Mini's 120 s result: 3 words although probes heard a lot of speech.
    pipeline["language"] = "auto"
    pipeline["asr"] = lambda a, b, language: (
        ("Chinese", ZH) if language is None else ("Chinese", "对。"))
    with pytest.raises(ValueError, match=r"still degenerate after retrying \(only \d+ letters/digits, while shorter probe clips"):
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)


def test_silence_and_music_intro_is_not_flagged(pipeline):
    # 60 s of silence/music hears nothing: probes are empty there, the window text is normal.
    pipeline["language"] = "auto"

    def asr(a, b, language):
        speech = b > 60
        if language is None:
            return ("Chinese", ZH) if a >= 60 else ("", "")
        return language, ZH * 3 if speech else ""
    pipeline["asr"] = asr
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert len(window_calls(pipeline)) == 2  # one call per window: no retry
    assert result["language"] == "zh" and len(result["segments"]) == 2


def test_music_only_window_follows_segment_language(pipeline):
    pipeline["language"] = "auto"
    pipeline["asr"] = lambda a, b, language: (
        ("English", "One two three four five six seven.") if language is None and a < 150 else
        ("", "") if language is None else (language, "One two three four five six seven. Then eight, nine and ten." if a < 150 else ""))
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    # The second window's probes heard nothing; it is still transcribed with the segment's language.
    assert [language for *_, language in window_calls(pipeline)] == ["English", "English"]
    assert result["language"] == "en" and len(result["segments"]) == 1


def test_undetectable_language_asks_user_to_set_it(pipeline):
    pipeline["language"] = "auto"
    pipeline["asr"] = lambda a, b, language: ("", "???")
    with pytest.raises(ValueError, match="(?i)set the recognition language"):
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)


def test_silence_returns_empty_segments_without_loading_aligner(pipeline):
    pipeline["language"] = "auto"
    pipeline["asr"] = lambda a, b, language: ("", "")
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert result == {"language": None, "segments": []}
    assert "align" not in pipeline["calls"]


@pytest.mark.parametrize("vocal_seconds", [150, 200.5])
def test_vocal_track_is_matched_to_raw_length(pipeline, vocal_seconds):
    # Re-encoded Demucs vocals can decode shorter or longer than the raw track.
    pipeline["audio"]["vocal.mp3"] = ramp(vocal_seconds, VOCAL_BASE)
    pipeline["asr"] = lambda a, b, language: (language, "One." if a < 1 else "Two.")
    result = qwen.transcribe_audio("raw.wav", "vocal.mp3", 0, 200)
    assert pipeline["calls"]["align_lengths"] == [round(s * SR) for _, s, _ in window_calls(pipeline)]
    assert len(result["segments"]) == 2


# ------------------------------------------------------------------
# Degenerate-output heuristics
# ------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("Yeah, yeah. " * 500, True),                                    # Mini: 6138 chars of this
    ("今天我们聊一聊怎么准备面试。" + "谢谢大家。" * 40, True),          # loops after a normal start
    ("Yeah, yeah, yeah.", False),                                    # too short to judge by itself
    ("if you if you if you if you want to know why they do what they do, ask them directly", False),
    ("哈哈哈哈哈哈哈哈 这个太好笑了", False),
    (ZH * 3, False),                                                 # the same sentence 3x is not a loop
])
def test_is_repetitive(text, expected):
    assert qwen.is_repetitive(text) is expected


def test_is_repetitive_ignores_real_documents():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for name in ("README.md", "translations/README.zh.md", "translations/README.ja.md", "translations/README.ru.md"):
        assert not qwen.is_repetitive((root / name).read_text(encoding="utf-8")), name


def test_degeneration_uses_probe_text_as_reference():
    heard = [ZH, ZH]
    assert qwen.degeneration("Yeah, yeah, yeah.") is None
    assert "letters/digits" in qwen.degeneration("对。", heard)
    assert qwen.degeneration(ZH * 2, heard) is None
    assert qwen.degeneration("对。", ["嗯。"]) is None   # probes heard too little to judge


def test_vote_and_probe_ranges():
    assert qwen._vote([]) is None
    assert qwen._vote([("English", "Yeah."), ("Chinese", ZH), ("Chinese", ZH)]) == "Chinese"
    assert qwen._vote([("English", "short"), ("Chinese", ZH)]) == "Chinese"  # tie -> more text
    assert qwen.probe_ranges(25 * SR) == [(0, 25 * SR)]
    assert qwen.probe_ranges(180 * SR) == [(20 * SR, 40 * SR), (80 * SR, 100 * SR), (140 * SR, 160 * SR)]
    for a, b in qwen.probe_ranges(45 * SR):
        assert 0 <= a < b <= 45 * SR and b - a == 20 * SR


def test_primary_language():
    assert qwen.primary_language("Chinese,English") == "Chinese"
    assert qwen.primary_language("cantonese") == "Cantonese" and qwen.iso_language("Cantonese") == "zh"
    assert qwen.primary_language("Klingon") is None and qwen.primary_language(None) is None


def test_match_length():
    wav = np.arange(5, dtype=np.float32)
    assert qwen.match_length(wav, 3).tolist() == [0, 1, 2]
    assert qwen.match_length(wav, 7).tolist() == [0, 1, 2, 3, 4, 0, 0]
    assert qwen.match_length(wav, 7).dtype == np.float32


# ------------------------------------------------------------------
# FFmpeg decoding
# ------------------------------------------------------------------

def test_load_audio_segment_decodes_16k_mono(tmp_path):
    path = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-ac", "2", "-ar", "44100", str(path)], check=True)
    wav = qwen.load_audio_segment(path, 1, 2)
    assert wav.dtype == np.float32 and abs(len(wav) - SR) <= SR // 100


def test_load_audio_segment_reports_ffmpeg_stderr(tmp_path):
    with pytest.raises(RuntimeError, match="FFmpeg could not decode") as error:
        qwen.load_audio_segment(tmp_path / "missing.wav", 0, 1)
    assert "missing.wav" in str(error.value).split("):", 1)[1]


# ------------------------------------------------------------------
# Engine wiring against fake qwen-asr / mlx-audio / torch modules
# ------------------------------------------------------------------

@pytest.fixture
def engines(monkeypatch):
    """Install fake engine modules; record constructor and call arguments."""
    calls = {"free": Mock()}
    monkeypatch.setattr(qwen, "_model_source", lambda repo_id: "src:" + repo_id)
    monkeypatch.setattr(qwen, "_torch_device", lambda: ("cuda:0", "bf16"))
    monkeypatch.setattr(qwen, "_free", calls["free"])
    monkeypatch.setattr(qwen, "check_cancel", lambda: None)
    item = lambda text, a, b: SimpleNamespace(text=text, start_time=a, end_time=b)

    class ASRModel:
        @classmethod
        def from_pretrained(cls, source, **kwargs):
            calls["asr_load"] = (source, kwargs)
            return cls()

        def transcribe(self, audio, language=None):
            calls.setdefault("asr", []).append((audio[1], len(audio[0]), language))
            calls.setdefault("asr_tokens", []).append(self.max_new_tokens)
            if calls.get("fail"):
                raise RuntimeError("CUDA out of memory")
            return [SimpleNamespace(language="English", text=" Hello, world. ")]

    class Aligner:
        @classmethod
        def from_pretrained(cls, source, **kwargs):
            calls["align_load"] = (source, kwargs)
            return cls()

        def align(self, audio, text, language):
            calls.setdefault("align", []).append((audio[1], text, language))
            if calls.get("fail"):
                raise RuntimeError("alignment failed")
            return [[item("Hello", 0.1, 0.4), item("world", 0.5, 0.9)]]

    class MLXModel:
        def __init__(self, source):
            self.source = source

        def generate(self, audio, **kwargs):
            calls.setdefault("mlx", []).append((self.source, len(audio), kwargs))
            if calls.get("fail"):
                raise RuntimeError("metal out of memory")
            if "text" in kwargs:  # forced aligner
                return iter([item("你", 0.0, 0.2), item("好", 0.2, 0.4)])
            return SimpleNamespace(text=" 你好。 ", language=["Chinese", "Chinese"])

    qwen_asr = types.ModuleType("qwen_asr")
    qwen_asr.Qwen3ASRModel, qwen_asr.Qwen3ForcedAligner = ASRModel, Aligner
    utils = types.ModuleType("mlx_audio.stt.utils")
    utils.load_model = MLXModel
    monkeypatch.setitem(sys.modules, "qwen_asr", qwen_asr)
    monkeypatch.setitem(sys.modules, "mlx_audio", types.ModuleType("mlx_audio"))
    monkeypatch.setitem(sys.modules, "mlx_audio.stt", types.ModuleType("mlx_audio.stt"))
    monkeypatch.setitem(sys.modules, "mlx_audio.stt.utils", utils)
    return calls


CLIPS = [np.zeros(SR, dtype=np.float32), np.zeros(SR // 10, dtype=np.float32)]


def test_transformers_transcribe_call_convention(engines):
    assert qwen._transcribe("transformers", "Qwen/Qwen3-ASR-1.7B", CLIPS, None) == \
        [("English", "Hello, world."), ("English", "Hello, world.")]
    source, kwargs = engines["asr_load"]
    assert source == "src:Qwen/Qwen3-ASR-1.7B"
    assert kwargs == {"dtype": "bf16", "device_map": "cuda:0", "max_inference_batch_size": 1,
                      "max_new_tokens": qwen.MAX_NEW_TOKENS}
    assert engines["asr"] == [(SR, SR, None), (SR, SR // 10, None)]
    # Budget by clip length (qwen-asr reads model.max_new_tokens on every generate).
    assert engines["asr_tokens"] == [qwen.token_budget(1), qwen.token_budget(0.1)]
    # A forced language is passed through and reported as-is.
    assert qwen._transcribe("transformers", "r", CLIPS[:1], "Japanese") == [("Japanese", "Hello, world.")]
    engines["free"].assert_called_with("transformers")


def test_mlx_transcribe_call_convention(engines):
    assert qwen._transcribe("mlx", "mlx-community/Qwen3-ASR-0.6B-8bit", CLIPS, None) == \
        [("Chinese", "你好。"), ("Chinese", "你好。")]
    source, length, kwargs = engines["mlx"][1]
    assert source == "src:mlx-community/Qwen3-ASR-0.6B-8bit" and length == SR // 10
    # Windows are <= 180 s and >= 0.1 s: one MLX chunk each, never zero-padded to 1 s.
    assert kwargs == {"language": None, "max_tokens": qwen.token_budget(0.1),
                      "chunk_duration": qwen.WINDOW_SECONDS + 1, "min_chunk_duration": qwen.MIN_WINDOW_SECONDS}
    assert qwen.MIN_WINDOW_SECONDS * SR <= SR // 10


def test_align_call_conventions(engines):
    jobs = [(CLIPS[0], "Hello, world.", "English")]
    assert qwen._align("transformers", "Qwen/Qwen3-ForcedAligner-0.6B", jobs) == \
        [[("Hello", 0.1, 0.4), ("world", 0.5, 0.9)]]
    assert engines["align_load"] == ("src:Qwen/Qwen3-ForcedAligner-0.6B", {"dtype": "bf16", "device_map": "cuda:0"})
    assert engines["align"] == [(SR, "Hello, world.", "English")]
    assert qwen._align("mlx", "m", [(CLIPS[0], "你好。", "Chinese")]) == [[("你", 0.0, 0.2), ("好", 0.2, 0.4)]]
    assert engines["mlx"][-1][2] == {"text": "你好。", "language": "Chinese"}


@pytest.mark.parametrize("engine", ["transformers", "mlx"])
def test_models_are_released_when_inference_fails(engines, engine):
    engines["fail"] = True
    with pytest.raises(RuntimeError):
        qwen._transcribe(engine, "r", CLIPS, None)
    engines["free"].assert_called_once_with(engine)
    with pytest.raises(RuntimeError):
        qwen._align(engine, "r", [(CLIPS[0], "Hi.", "English")])
    assert engines["free"].call_count == 2


def test_free_tolerates_missing_engine_library(monkeypatch):
    monkeypatch.setitem(sys.modules, "mlx", None)  # import mlx.core -> ImportError
    monkeypatch.setitem(sys.modules, "mlx.core", None)
    qwen._free("mlx")


@pytest.mark.parametrize("cuda,bf16,expected", [
    (True, True, ("cuda:0", "bfloat16")),
    (True, False, ("cuda:0", "float16")),
    (False, False, ("cpu", "float32")),
])
def test_torch_device_and_dtype(monkeypatch, cuda, bf16, expected):
    fake = types.ModuleType("torch")
    fake.bfloat16, fake.float16, fake.float32 = "bfloat16", "float16", "float32"
    fake.cuda = SimpleNamespace(is_available=lambda: cuda, is_bf16_supported=lambda: bf16)
    monkeypatch.setitem(sys.modules, "torch", fake)
    assert qwen._torch_device() == expected


# ------------------------------------------------------------------
# Token budget, forced wrong language, all probes unusable
# ------------------------------------------------------------------

def test_token_budget_scales_with_clip_length():
    assert qwen.probe_token_budget(20) <= 256                      # a looping 20 s probe stops early
    assert 2048 < qwen.token_budget(180) <= qwen.MAX_NEW_TOKENS   # at least the old flat cap for a full window
    assert qwen.token_budget(3000) == qwen.MAX_NEW_TOKENS
    # Enough for very fast speech: ~8 chars/s Chinese is ~6 tokens/s, plus the language prefix.
    for seconds in (0.1, 5, 20, 60, 180):
        assert qwen.token_budget(seconds) >= 8 * seconds + 20


def test_forced_wrong_language_is_caught(pipeline):
    """Mini fix2/fix3 cs_en_forced: code-switched zh audio forced to en.

    The full window gave "Yeah, yeah, yeah."; the 60 s retry then "succeeded" with Chinese text,
    which went downstream as English. The probes heard Chinese, so it must fail before retrying.
    """
    pipeline["language"] = "en"
    pipeline["asr"] = lambda a, b, language: ("Chinese,English", ZH) if language is None \
        else (language, "Yeah, yeah, yeah." if b - a > qwen.RETRY_WINDOW_SECONDS + 1 else ZH * 6)
    with pytest.raises(ValueError, match=r"0\.0-150\.\d+s: the selected recognition language \(English\) may not match "
                                         r"the audio \(only \d+ letters/digits, .*the probe clips sound like Chinese\)\. "
                                         r"Use auto, or switch the Qwen3-ASR model size"):
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    calls = pipeline["calls"]["asr"]
    # Long window -> sparse -> lazy auto probes -> mismatch: no retry is attempted.
    assert calls[0][2] == "English" and all(language is None for *_, language in calls[1:])


def test_english_only_model_does_not_advise_auto(monkeypatch):
    monkeypatch.setattr(qwen, "load_key_or", lambda key, default: qwen.FOURIER_MODEL)
    message = str(qwen.language_mismatch_error("0.0-60.0s", "English", "Hangul text"))
    assert "English-only" in message and "'1.7b'" in message and "Use auto" not in message


def test_forced_loop_with_matching_probes_retries_normally(pipeline):
    # A real glitch in the selected language: probes agree, the shorter retry is accepted.
    pipeline["language"] = "zh"
    pipeline["asr"] = lambda a, b, language: ("Chinese", ZH) if language is None else \
        (language, "谢谢大家。" * 300 if b - a > qwen.RETRY_WINDOW_SECONDS + 1 else ZH * 6)
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert result["language"] == "zh" and all(segment["text"] == ZH * 6 for segment in result["segments"])
    assert any(language is None for *_, language in pipeline["calls"]["asr"])  # probes ran only for the loop


def test_forced_cantonese_probes_match_chinese():
    assert qwen.probe_mismatch([("Cantonese", ZH)], "Chinese") is None
    assert qwen.probe_mismatch([("English", "Hi."), ("Chinese", ZH)], "Chinese") is None  # one agreeing probe is enough
    assert qwen.probe_mismatch([("Chinese", ZH), ("Chinese", ZH)], "English") == "Chinese"
    assert qwen.probe_mismatch([("Chinese", "好。")], "English") is None                  # heard too little to judge
    assert qwen.probe_mismatch([], "English") is None


KO = "처음에는 버스카드도 없어서 당황했지만 결국 해냈습니다. 언어도 그리고 유머 코드도 그리고 모든 시스템이 달라져 있었어요."


@pytest.mark.parametrize("configured,text", [("en", KO), ("zh", KO), ("ja", ZH * 4)])
def test_forced_language_in_the_wrong_script_fails_without_extra_inference(pipeline, configured, text):
    # Mini: ko forced to en/zh kept writing Korean, cs forced to ja wrote Chinese; nothing degenerate.
    pipeline["language"] = configured
    # Normal speech density (not sparse), so only the text check can catch it.
    pipeline["asr"] = lambda a, b, language: (language, " ".join(f"{text}{i}" for i in range(max(1, int((b - a) // 10)))))
    with pytest.raises(ValueError, match=r"may not match the audio \(.*\((Hangul|Chinese) text\)\)\. Use auto"):
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert all(language is not None for *_, language in pipeline["calls"]["asr"])  # no probes were run
    assert "align" not in pipeline["calls"]


@pytest.mark.parametrize("configured,text", [
    ("zh", ZH), ("yue", ZH), ("ko", KO),
    ("ja", "今日はZoomでミーティングがあります。東京本社の田中さんと打ち合わせをしました。"),
    ("en", "Today we met 田中 and 佐藤 at the 東京 office, then flew to 北京 for the launch with the whole team."),
])
def test_forced_language_in_the_right_script_passes(pipeline, configured, text):
    pipeline["language"] = configured
    # Numbered so the sentences are not an exact back-to-back loop.
    pipeline["asr"] = lambda a, b, language: (language, " ".join(f"{text}{i}" for i in range(max(1, int((b - a) // 10)))))
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert result["language"] == configured and len(result["segments"]) == 2


@pytest.mark.parametrize("name,iso", [
    ("README.md", "en"), ("translations/README.zh.md", "zh"), ("translations/README.zh-TW.md", "zh"),
    ("translations/README.ja.md", "ja"), ("translations/README.ru.md", "ru"), ("translations/README.es.md", "es"),
])
def test_script_check_accepts_real_documents(name, iso):
    # Code-switched real text: Chinese/Japanese READMEs are full of English, links and code.
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / name).read_text(encoding="utf-8")
    assert qwen.script_mismatch(text, iso) is None


@pytest.mark.parametrize("text,iso,expected", [
    (KO, "en", "Hangul text"), (KO, "zh", "Hangul text"), (KO, "ja", "Hangul text"),
    (ZH * 3, "ja", "Chinese text"), ("今日はいい天気ですね。散歩に行きましょう。" * 4, "zh", "Japanese text"),
    ("Hello everyone, welcome to the meeting today. " * 4, "ru", "Latin text"),
    ("Привет всем, добро пожаловать на встречу. " * 4, "en", "Cyrillic text"),
    ("Yeah, yeah, yeah.", "zh", None),                             # too little text to judge
    ("我明天有个meeting，要做presentation给client，然后double check一下budget。", "zh", None),
    ("本日は晴天なり。東京都知事選挙結果発表会場より中継致します。" * 4, "ja", None),  # kanji-heavy Japanese
    ("Bonjour à tous, merci d'être venus aujourd'hui." * 4, "en", None),  # Latin vs Latin: not detectable
])
def test_script_mismatch(text, iso, expected):
    reason = qwen.script_mismatch(text, iso)
    assert (reason is None) if expected is None else (expected in reason)


def test_probe_budget_is_tighter_but_does_not_cut_normal_probes(pipeline):
    assert qwen.probe_token_budget(20) <= 128 < qwen.token_budget(20)
    # A normal 20 s Chinese probe (~190 chars on the Mini) needs ~100-140 tokens; English ~70 words ~90.
    assert qwen.probe_token_budget(20) >= 100
    pipeline["language"] = "auto"
    pipeline["asr"] = code_switched
    qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    budgets = pipeline["calls"]["tokens"]
    assert {tokens for language, _, tokens in budgets if language is None} == {qwen.probe_token_budget(20)}
    assert all(tokens is None for language, _, tokens in budgets if language is not None)  # windows: default budget


def test_forced_language_normal_speech_is_not_probed(pipeline):
    pipeline["language"] = "zh"
    pipeline["asr"] = lambda a, b, language: (language, ZH * max(1, int((b - a) // 10)))
    qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert all(language == "Chinese" for *_, language in pipeline["calls"]["asr"])  # no probes at all


def test_forced_language_silence_and_music_is_not_flagged(pipeline):
    # Sparse windows are probed, but probes of silence/music hear nothing, so nothing is flagged.
    pipeline["language"] = "zh"
    pipeline["asr"] = lambda a, b, language: ("", "") if language is None else (language, "" if b <= 60 else "我们。")
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert [segment["text"] for segment in result["segments"]] == ["我们。", "我们。"]


def test_forced_language_sparse_but_real_speech_passes(pipeline):
    # A few real words in a long window: probes hear about as much, so it is accepted.
    pipeline["language"] = "zh"
    pipeline["asr"] = lambda a, b, language: (("Chinese", "好的，谢谢大家。") if language is None
                                              else (language, "好的，谢谢大家。今天就到这里。"))
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert len(result["segments"]) == 2


def test_auto_all_probes_looping_reprobes_with_shorter_clips(pipeline):
    pipeline["language"] = "auto"

    def asr(a, b, language):
        if language is None:
            if b - a > qwen.REPROBE_SECONDS + 1:
                return "English", "Yeah, yeah. " * 100      # every 20 s probe loops
            return "Chinese", ZH                              # 10 s re-probes work
        return language, ZH * max(1, int((b - a) // 10))
    pipeline["asr"] = asr
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    reprobes = [s for _, s, language in pipeline["calls"]["asr"] if language is None and s <= qwen.REPROBE_SECONDS + 1]
    assert len(reprobes) > 3 and result["language"] == "zh"
    assert [language for *_, language in window_calls(pipeline)] == ["Chinese", "Chinese"]


def test_auto_all_probes_unusable_fails_instead_of_guessing(pipeline):
    pipeline["language"] = "auto"
    pipeline["asr"] = lambda a, b, language: ("English", "Yeah, yeah. " * 100) if language is None \
        else pytest.fail("must not transcribe without a language")
    with pytest.raises(ValueError, match="could not determine the language: every probe clip looped"):
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)


# ------------------------------------------------------------------
# Round 4 follow-ups: word times inside the audio, per-window script check, message
# ------------------------------------------------------------------

def test_attach_words_clamps_times_to_the_window():
    items = [("uno", 0.5, 1.0), ("dos", 79.0, 81.5), ("tres", 90.0, 95.0), ("cuatro", -1.0, 0.2)]
    words = qwen.attach_words("uno dos tres cuatro", items, offset=641.92, limit=78.06)
    # 641.92 + 78.06 = 719.98: the window end is the latest possible time.
    assert [(w["start"], w["end"]) for w in words] == [
        (642.42, 642.92), (719.98, 719.98), (719.98, 719.98), (641.92, 642.12)]
    assert all(641.92 <= w["start"] <= w["end"] <= round(641.92 + 78.06, 3) for w in words)
    assert words[1] == {"word": "dos", "start": 719.98, "end": 719.98}
    # Without a limit (callers that know no length) only the lower bound applies, as before.
    assert qwen.attach_words("uno", [("uno", 90.0, 95.0)], offset=0)[0]["end"] == 95.0


def test_words_never_pass_the_window_or_audio_end(pipeline):
    """Mini: 720 s English forced to es, the last window was translated; 69 words ended past 719.98 s."""
    pipeline["language"] = "es"
    long_text = " ".join(f"palabra{i}" for i in range(300))  # the fake aligner gives token i the time 0.5 + i s
    pipeline["asr"] = lambda a, b, language: (language, long_text)
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    window_ends = [a + s for a, s, _ in window_calls(pipeline)]
    for segment, window_end in zip(result["segments"], window_ends):
        assert all(0 <= w["start"] <= w["end"] <= window_end + 1e-3 for w in segment["words"])
    assert max(w["end"] for seg in result["segments"] for w in seg["words"]) <= 200
    assert cache.valid_result(result)


def test_forced_wrong_script_fails_on_the_first_window(pipeline):
    pipeline["language"] = "en"
    pipeline["asr"] = lambda a, b, language: (language, " ".join(f"{KO}{i}" for i in range(max(1, int((b - a) // 10)))))
    with pytest.raises(ValueError, match=r"output for 0\.0-150\.\d+s: the selected recognition language \(English\).*Hangul text"):
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert len(window_calls(pipeline)) == 1  # the second window was never transcribed


def test_per_window_check_tolerates_an_english_heavy_window_in_chinese(pipeline):
    # A mostly-English clip inside a Chinese video: that window alone is ~90% Latin letters.
    english = "Hello everyone, today we talk about the product launch plan and the marketing budget, 然后"
    pipeline["language"] = "zh"
    pipeline["asr"] = lambda a, b, language: (language, " ".join(
        f"{ZH if a < 150 else english}{i}" for i in range(max(1, int((b - a) // 10)))))
    result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    assert result["language"] == "zh" and len(result["segments"]) == 2
    assert qwen.script_mismatch(" ".join(f"{english}{i}" for i in range(5)), "zh")  # the looser whole-text limit alone would fail it


@pytest.mark.parametrize("text", ["네.", "好。", KO[:20]])
def test_per_window_check_ignores_short_text(text):
    assert qwen.script_mismatch(text, "en", **qwen.WINDOW_SCRIPT_LIMITS) is None


def test_probe_mismatch_message_is_not_repetitive(pipeline):
    pipeline["language"] = "en"
    pipeline["asr"] = lambda a, b, language: ("Chinese,English", ZH) if language is None \
        else (language, "Yeah, yeah, yeah.")
    with pytest.raises(ValueError) as error:
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 200)
    message = str(error.value)
    assert message.count("probe clips") == 2 and message.count("auto-detected probe clips of it") == 1
    assert "; the probe clips sound like Chinese). Use auto" in message


@pytest.mark.parametrize("text,tokens,expected", [
    ("今日は２０２６年です。", ["今日", "は", "2", "0", "2", "6", "年", "です"],
     ["今日", "は", "２", "０", "２", "６", "年", "です。"]),
    ("ＡＩ ニュースです。", ["AI", "ニュース", "です"], ["ＡＩ", "ニュース", "です。"]),
    ("①テストです。", ["1", "テスト", "です"], ["①", "テスト", "です。"]),
    ("ｶﾞｯﾂです。", ["ガッツ", "です"], ["ｶﾞｯﾂ", "です。"]),
    ("㍿です。", ["株式", "会社", "です"], ["㍿", "です。"]),
])
def test_attach_words_preserves_original_normalized_characters(text, tokens, expected):
    assert words(text, tokens) == expected


def test_normalized_japanese_words_reach_subtitle_timestamps():
    import pandas as pd
    from core._6_gen_sub import get_sentence_timestamps
    aligned = qwen.attach_words("ＡＩ ニュースです。", [("AI", 0, 1), ("ニュース", 1, 2), ("です", 2, 3)])
    frame = pd.DataFrame(aligned).rename(columns={"word": "text"})
    assert get_sentence_timestamps(frame, pd.DataFrame({"Source": ["ＡＩ ニュースです。"]})) == [(0.0, 3.0)]


def test_compatibility_character_uses_all_its_token_timestamps():
    assert qwen.attach_words("㍿", [("株式", 0, 1), ("会社", 1, 2)], offset=5) == [
        {"word": "㍿", "start": 5.0, "end": 7.0}
    ]


# ------------------------------------------------------------------
# Optional audio.cpp engine (HTTP to a user-run server; no server needed here)
# ------------------------------------------------------------------

@pytest.fixture
def audiocpp(monkeypatch):
    """Fake requests.post for the audio.cpp /v1/tasks/run route; records every request."""
    import base64, io, wave
    calls = []

    class Response:
        def __init__(self, status, body):
            self.status_code, self.ok, self._body, self.text = status, status < 400, body, str(body)

        def json(self):
            return self._body

    def post(url, json, timeout):
        request = json["request"]
        with wave.open(io.BytesIO(base64.b64decode(request["audio_base64"]))) as stream:
            frames = stream.getnframes()
            assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (1, 2, SR)
        calls.append((url, json["model"], {k: v for k, v in request.items() if k != "audio_base64"}, frames))
        if json["model"] == "missing":
            return Response(500, {"error": {"message": "unknown model id: missing"}})
        if "text" in request:  # aligner
            return Response(200, {"words": [{"word": "Hello", "start_sample": 1600, "end_sample": 6400},
                                            {"word": "world", "start_sample": 8000, "end_sample": 14400}]})
        return Response(200, {"text": " Hello, world. ", "language": "English"})

    requests = types.ModuleType("requests")
    requests.post, requests.ConnectionError = post, ConnectionError
    requests.Timeout = TimeoutError
    monkeypatch.setitem(sys.modules, "requests", requests)
    monkeypatch.setattr(qwen, "load_key_or", lambda key, default: default)
    monkeypatch.setattr(qwen, "check_cancel", lambda: None)
    return calls


@pytest.fixture
def audiocpp_responses(audiocpp, monkeypatch):
    def respond(*bodies):
        responses = [SimpleNamespace(ok=True, json=Mock(return_value=body)) for body in bodies]
        monkeypatch.setattr(sys.modules["requests"], "post", Mock(side_effect=responses))
        return responses
    return respond


def test_audiocpp_is_opt_in_and_needs_no_python_engine(platform_env):
    platform_env(False, set())  # neither qwen-asr nor mlx-audio installed
    assert qwen.resolve_engine("audiocpp") == "audiocpp"
    platform_env(False, {"qwen_asr"})
    assert qwen.resolve_engine("auto") == "transformers"


def test_audiocpp_transcribe_and_align_requests(audiocpp):
    with qwen.asr_session("audiocpp", "Qwen3-ASR-1.7B") as run:
        assert run(CLIPS[0], None) == ("English", "Hello, world.")
        assert run(CLIPS[0], "Chinese", 50) == ("Chinese", "Hello, world.")
    url, model, request, frames = audiocpp[0]
    assert url == qwen.AUDIOCPP_URL + "/v1/tasks/run" and model == "Qwen3-ASR-1.7B" and frames == SR
    # VideoLingo already windows the audio; audio.cpp must not chunk it again.
    assert request == {"audio_chunk_mode": "none", "max_tokens": qwen.token_budget(1)}
    assert audiocpp[1][2] == {"audio_chunk_mode": "none", "max_tokens": 50, "language": "Chinese"}
    jobs = [(CLIPS[0], "Hello, world.", "English")]
    assert qwen._align("audiocpp", "Qwen3-ForcedAligner-0.6B", jobs) == [[("Hello", 0.1, 0.4), ("world", 0.5, 0.9)]]
    assert audiocpp[-1][1:3] == ("Qwen3-ForcedAligner-0.6B", {"text": "Hello, world.", "language": "English"})
    qwen._free("audiocpp")  # nothing to release locally


@pytest.mark.parametrize("body", [{}, {"language": "English"}, {"text": None}, {"text": 1},
                                  {"text": []}, None, []])
def test_audiocpp_requires_text(audiocpp_responses, body):
    audiocpp_responses(body)
    with qwen.asr_session("audiocpp", "Qwen3-ASR-1.7B") as run:
        with pytest.raises(RuntimeError, match=r"audio\.cpp.*Qwen3-ASR-1.7B.*missing 'text'"):
            run(CLIPS[0], None)


@pytest.mark.parametrize("text", ["", " \t\n "])
def test_audiocpp_accepts_no_speech(audiocpp_responses, text):
    audiocpp_responses({"text": text})
    with qwen.asr_session("audiocpp", "Qwen3-ASR-1.7B") as run:
        assert run(CLIPS[0], "English") == ("English", "")


@pytest.mark.parametrize("body", [{}, {"words": None}, {"words": {}}, {"words": ""}, None, []])
def test_audiocpp_requires_words(audiocpp_responses, body):
    audiocpp_responses(body)
    with pytest.raises(RuntimeError, match=r"audio\.cpp.*Qwen3-ForcedAligner-0.6B.*missing 'words'"):
        qwen._align("audiocpp", "Qwen3-ForcedAligner-0.6B", [(CLIPS[0], "Hello", "English")])


def test_audiocpp_rejects_empty_alignment_for_transcript(audiocpp_responses):
    audiocpp_responses({"words": []})
    with pytest.raises(RuntimeError, match=r"audio\.cpp.*Qwen3-ForcedAligner-0.6B.*empty 'words'"):
        qwen._align("audiocpp", "Qwen3-ForcedAligner-0.6B", [(CLIPS[0], "Hello", "English")])


def test_audiocpp_accepts_empty_alignment_for_empty_text(audiocpp_responses):
    audiocpp_responses({"words": []})
    assert qwen._align("audiocpp", "Qwen3-ForcedAligner-0.6B", [(CLIPS[0], "", "English")]) == [[]]


@pytest.mark.parametrize("item", [
    None, "Hello", {},
    {"start_sample": 0, "end_sample": 1600},
    {"word": "Hello", "end_sample": 1600},
    {"word": "Hello", "start_sample": 0},
    {"word": None, "start_sample": 0, "end_sample": 1600},
    {"word": "Hello", "start_sample": "0", "end_sample": 1600},
    {"word": "Hello", "start_sample": 0, "end_sample": None},
    {"word": "Hello", "start_sample": False, "end_sample": 1600},
    {"word": "Hello", "start_sample": 0, "end_sample": float("nan")},
])
def test_audiocpp_rejects_malformed_words(audiocpp_responses, item):
    audiocpp_responses({"words": [item]})
    with pytest.raises(RuntimeError, match=r"audio\.cpp.*Qwen3-ForcedAligner-0.6B.*malformed 'words' item"):
        qwen._align("audiocpp", "Qwen3-ForcedAligner-0.6B", [(CLIPS[0], "Hello", "English")])


def test_audiocpp_rejects_malformed_json(audiocpp_responses):
    response, = audiocpp_responses({})
    response.json.side_effect = ValueError("invalid JSON")
    with pytest.raises(RuntimeError, match=r"audio\.cpp.*Qwen3-ASR-1.7B.*malformed JSON"):
        qwen._audiocpp("Qwen3-ASR-1.7B", {})


@pytest.mark.parametrize("field", ["text", "words"])
def test_audiocpp_incomplete_results_are_not_cached(audiocpp_responses, monkeypatch, tmp_path, field):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "asr")
    monkeypatch.setattr(qwen, "resolve_engine", lambda: "audiocpp")
    monkeypatch.setattr(qwen, "model_size", lambda: "1.7b")
    monkeypatch.setattr(qwen, "load_key", lambda key: "en")
    monkeypatch.setattr(qwen, "load_audio_segment", lambda *args: CLIPS[0])
    monkeypatch.setattr(qwen, "trim_speech_windows", lambda raw, windows: windows)
    audiocpp_responses(*([{}] if field == "text" else [{"text": "Hello, world."}, {}]))

    # Match _2_asr's ordering: only write a result after transcription succeeds.
    with pytest.raises(RuntimeError, match=f"missing '{field}'"):
        result = qwen.transcribe_audio("raw.wav", "raw.wav", 0, 1)
        cache.write_result("key", "0_1", result, "en")
    assert list(cache.CACHE_DIR.rglob("*")) == []


def test_audiocpp_errors_name_the_server(audiocpp, monkeypatch):
    with pytest.raises(RuntimeError, match="unknown model id: missing"):
        qwen._audiocpp("missing", {"audio_base64": qwen._wav_base64(CLIPS[0])})

    def refused(*args, **kwargs):
        raise ConnectionError("refused")
    monkeypatch.setattr(sys.modules["requests"], "post", refused)
    with pytest.raises(RuntimeError, match="audio.cpp server is not reachable at http://127.0.0.1:8080"):
        qwen._audiocpp("Qwen3-ASR-1.7B", {})


def test_audiocpp_timeout_explains_fix(audiocpp, monkeypatch):
    requests = sys.modules["requests"]
    monkeypatch.setattr(requests, "post", Mock(side_effect=requests.Timeout("read timed out")))
    with pytest.raises(RuntimeError, match=r"audio\.cpp.*timed out") as error:
        qwen._audiocpp("Qwen3-ASR-1.7B", {})
    message = str(error.value)
    assert "server is running and reachable at " + qwen.AUDIOCPP_URL in message
    assert "raising the request timeout (currently 600s)" in message
    assert isinstance(error.value.__cause__, requests.Timeout)


def test_audiocpp_uses_windows_its_aligner_accepts(pipeline, monkeypatch):
    monkeypatch.setattr(qwen, "resolve_engine", lambda requested=None: "audiocpp")
    pipeline["asr"] = lambda a, b, language: (language, "Hello, world.")
    qwen.transcribe_audio("raw.wav", "vocal.mp3", 0, 200)
    assert pipeline["calls"]["session"] == ("audiocpp", "Qwen3-ASR-0.6B")
    assert pipeline["calls"]["align"][1] == "Qwen3-ForcedAligner-0.6B"
    lengths = [seconds for _, seconds, _ in window_calls(pipeline)]
    assert sum(lengths) == pytest.approx(200) and max(lengths) <= qwen.AUDIOCPP_WINDOW_SECONDS < 115


def test_qwen_keeps_run_settings_across_clips_and_cache(tmp_path, monkeypatch, audiocpp):
    from core import _2_asr as asr

    monkeypatch.chdir(tmp_path)
    media = tmp_path / "input.wav"
    media.write_bytes(b"same media")
    initial = dict(runtime="local", backend="qwen", language="en", qwen_model="1.7b",
                   qwen_engine="audiocpp", audiocpp_url="http://first")
    current = initial.copy()
    config = {"whisper": current, "whisper.runtime": "local", "demucs": False}

    def clips(*args):
        yield 0, 1
        current.update(language="zh", qwen_model="0.6b", qwen_engine="mlx", audiocpp_url="http://other")
        yield 1, 2

    monkeypatch.setattr(asr, "load_key", config.__getitem__)
    monkeypatch.setattr(asr, "find_media_file", lambda: (media, "audio"))
    monkeypatch.setattr(asr, "prepare_audio", lambda *args: asr._RAW_AUDIO_FILE)
    monkeypatch.setattr(asr, "split_audio", clips)
    monkeypatch.setattr(asr, "update_key", lambda *args: None)
    monkeypatch.setattr(asr, "save_results", lambda df: None)
    monkeypatch.setattr(qwen, "load_key_or", lambda key, default: current.get(key.split(".")[-1], default))
    monkeypatch.setattr(qwen, "_model_source", lambda repo: pytest.fail(f"unexpected model download: {repo}"))
    monkeypatch.setattr(qwen, "load_key", lambda key: current[key.split(".")[-1]])
    monkeypatch.setattr(qwen, "load_audio_segment", lambda *args: CLIPS[0])
    monkeypatch.setattr(qwen, "trim_speech_windows", lambda raw, windows: windows)
    asr.transcribe.__wrapped__()
    entry = cache.read_result(cache.cache_key(media, initial, False), "complete")
    assert entry["language"] == "en"
    assert [s["start"] for s in entry["result"]["segments"]] == [0.1, 1.1]
    assert [(url, model, request["language"]) for url, model, request, _ in audiocpp] == [
        ("http://first/v1/tasks/run", "Qwen3-ASR-1.7B", "English"),
        ("http://first/v1/tasks/run", "Qwen3-ForcedAligner-0.6B", "English"),
    ] * 2
    assert cache.read_result(cache.cache_key(media, current, False), "complete") is None
    assert cache.cache_key(media, dict(initial, audiocpp_url="http://other"), False) != cache.cache_key(media, initial, False)
    current.update(initial)
    monkeypatch.setattr(asr, "split_audio", lambda *args: pytest.fail("expected the completed cache"))
    asr.transcribe.__wrapped__()


# ------------------------------------------------------------------
# Optional Oruk Fourier 2B (English-only, CC BY-NC 4.0)
# ------------------------------------------------------------------

def test_fourier_model_size_and_english_only_language():
    assert qwen.model_size("oruk-fourier-2b") == qwen.FOURIER_MODEL
    assert qwen.model_size("ORUK-FOURIER-2B") == qwen.FOURIER_MODEL
    assert qwen.qwen_language("en", model=qwen.FOURIER_MODEL) == "English"
    assert qwen.qwen_language("auto", model=qwen.FOURIER_MODEL) is None
    assert qwen.qwen_language(None, model=qwen.FOURIER_MODEL) is None
    for code in ("zh", "ja", "es"):
        with pytest.raises(ValueError, match="English-only"):
            qwen.qwen_language(code, model=qwen.FOURIER_MODEL)


def test_fourier_engine_resolution(platform_env, monkeypatch):
    # audiocpp works cross-platform with no Python ML packages installed.
    platform_env(False, set())
    monkeypatch.setattr(qwen, "_transformers_version", lambda: None)
    assert qwen.resolve_engine("audiocpp", model=qwen.FOURIER_MODEL) == "audiocpp"

    # mlx is explicitly rejected even on Apple Silicon with mlx_audio installed.
    platform_env(True, {"mlx_audio", "torch"})
    monkeypatch.setattr(qwen, "_transformers_version", lambda: "5.21.0")
    with pytest.raises(ValueError, match=r"not supported by the 'mlx' engine.*audiocpp.*5\.21"):
        qwen.resolve_engine("mlx", model=qwen.FOURIER_MODEL)

    # auto on Apple Silicon never selects mlx; uses native transformers >= 5.21 when present.
    assert qwen.resolve_engine("auto", model=qwen.FOURIER_MODEL) == "transformers"
    assert qwen.resolve_engine("transformers", model=qwen.FOURIER_MODEL) == "transformers"

    # Dev / post-5.21 versions satisfy >= 5.21 (oruk/oruk-fourier-2b was exported with 5.21.0.dev0).
    for version in ("5.21.0.dev0", "5.21.0", "5.24.1", "6.0.0"):
        monkeypatch.setattr(qwen, "_transformers_version", lambda v=version: v)
        assert qwen.resolve_engine("transformers", model=qwen.FOURIER_MODEL) == "transformers"

    # Older transformers (< 5.21) or missing torch fail cleanly with guidance.
    for installed, version in (
        ({"torch", "qwen_asr"}, None),
        ({"torch", "qwen_asr"}, "4.57.6"),
        ({"torch", "mlx_audio"}, "5.14.0"),
        ({"torch"}, "5.20.9"),
        ({"qwen_asr"}, "5.21.0"),
    ):
        platform_env(True, installed)
        monkeypatch.setattr(qwen, "_transformers_version", lambda v=version: v)
        with pytest.raises(ImportError, match=r"transformers >= 5\.21.*audiocpp"):
            qwen.resolve_engine("transformers", model=qwen.FOURIER_MODEL)
        with pytest.raises(ImportError, match=r"transformers >= 5\.21.*audiocpp"):
            qwen.resolve_engine("auto", model=qwen.FOURIER_MODEL)


def test_fourier_resolve_engine_reads_configured_model_when_unpassed(platform_env, monkeypatch):
    platform_env(True, {"mlx_audio"})
    monkeypatch.setattr(qwen, "_transformers_version", lambda: "5.14.0")
    monkeypatch.setattr(
        qwen,
        "load_key_or",
        lambda key, default: {"whisper.qwen_engine": "auto", "whisper.qwen_model": qwen.FOURIER_MODEL}.get(key, default),
    )
    with pytest.raises(ImportError, match=r"transformers >= 5\.21"):
        qwen.resolve_engine()


def test_fourier_audiocpp_end_to_end_uses_fourier_model_id_and_90s_windows(audiocpp, monkeypatch):
    audio = {"raw.wav": ramp(120, RAW_BASE), "vocal.mp3": ramp(120, VOCAL_BASE)}
    monkeypatch.setattr(qwen, "model_size", lambda requested=None: qwen.FOURIER_MODEL)
    monkeypatch.setattr(qwen, "resolve_engine", lambda requested=None, model=None: "audiocpp")
    monkeypatch.setattr(qwen, "load_key", lambda key: {"whisper.language": "en"}[key])
    monkeypatch.setattr(qwen, "load_audio_segment", lambda path, start, end: audio[path])
    monkeypatch.setattr(qwen, "trim_speech_windows", lambda raw, windows: windows)

    result = qwen.transcribe_audio("raw.wav", "vocal.mp3", 10, 130)

    asr_calls = [call for call in audiocpp if "text" not in call[2]]
    forced_asr_calls = [call for call in asr_calls if "language" in call[2]]
    align_calls = [call for call in audiocpp if "text" in call[2]]
    assert len(forced_asr_calls) == 2 and len(align_calls) == 2
    assert all(call[1] == "Oruk-Fourier-2B" for call in asr_calls)
    assert all(call[2]["language"] == "English" for call in forced_asr_calls)
    assert sum(call[3] for call in forced_asr_calls) == 120 * SR
    assert all(call[3] <= qwen.AUDIOCPP_WINDOW_SECONDS * SR for call in forced_asr_calls)
    assert all(call[1] == "Qwen3-ForcedAligner-0.6B" for call in align_calls)
    assert result["language"] == "en"
    assert [seg["text"] for seg in result["segments"]] == ["Hello, world.", "Hello, world."]
    assert cache.valid_result(result)


def _install_fake_native_transformers(monkeypatch, parsed_output=None, align_output=None):
    """Install lightweight fake transformers + torch modules to exercise the native >= 5.21 path."""
    events = {"processor_loads": [], "asr_loads": [], "aligner_loads": [], "generate": [], "align": []}

    class FakeTensor:
        def __init__(self, shape):
            self.shape = shape

        def __getitem__(self, item):
            # output_ids[:, prompt_len:] -> return a slice marker with remaining length
            if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], slice):
                start = item[1].start or 0
                return FakeTensor((self.shape[0], self.shape[1] - start))
            return self

    class FakeBatch(dict):
        def to(self, device, dtype):
            events["last_to"] = (device, dtype)
            return self

    class FakeProcessor:
        def apply_transcription_request(self, audio, language=None, return_tensors=None):
            events["last_request"] = {"frames": len(audio), "language": language, "return_tensors": return_tensors}
            return FakeBatch({"input_ids": FakeTensor((1, 4)), "input_features": FakeTensor((1, 128, 10))})

        def decode(self, generated_ids, return_format="raw"):
            events["last_decode"] = {"shape": generated_ids.shape, "return_format": return_format}
            if parsed_output is not None:
                return parsed_output
            return [{"language": "English", "transcription": " Hello, Fourier. "}]

        def prepare_forced_aligner_inputs(self, audio, transcript, language=None, return_tensors=None):
            events["align"].append({"frames": len(audio), "transcript": transcript, "language": language,
                                    "return_tensors": return_tensors})
            return FakeBatch({"input_ids": FakeTensor((1, 6))}), [["Hello", "Fourier"]]

        def decode_forced_alignment(self, logits, input_ids, word_lists, timestamp_token_id):
            events["last_align_decode"] = {"logits": logits, "word_lists": word_lists,
                                           "timestamp_token_id": timestamp_token_id}
            if align_output is not None:
                return align_output
            return [[{"text": "Hello", "start_time": 0.1, "end_time": 0.4},
                     {"text": "Fourier", "start_time": 0.5, "end_time": 0.9}]]

    class FakeASRModel:
        def to(self, device):
            events["asr_device"] = device
            return self

        def eval(self):
            events["asr_eval"] = True
            return self

        def generate(self, **kwargs):
            events["generate"].append(kwargs["max_new_tokens"])
            return FakeTensor((1, 12))

    class FakeAlignerModel:
        config = SimpleNamespace(timestamp_token_id=999)

        def to(self, device):
            events["aligner_device"] = device
            return self

        def eval(self):
            events["aligner_eval"] = True
            return self

        def __call__(self, **kwargs):
            return SimpleNamespace(logits="fake-logits")

    class FakeAutoProcessor:
        @staticmethod
        def from_pretrained(source, **kwargs):
            events["processor_loads"].append((source, kwargs))
            return FakeProcessor()

    class FakeAutoModelForMultimodalLM:
        @staticmethod
        def from_pretrained(source, **kwargs):
            events["asr_loads"].append((source, kwargs))
            return FakeASRModel()

    class FakeAutoModelForTokenClassification:
        @staticmethod
        def from_pretrained(source, **kwargs):
            events["aligner_loads"].append((source, kwargs))
            return FakeAlignerModel()

    fake_transformers = types.ModuleType("transformers")
    fake_transformers.AutoProcessor = FakeAutoProcessor
    fake_transformers.AutoModelForMultimodalLM = FakeAutoModelForMultimodalLM
    fake_transformers.AutoModelForTokenClassification = FakeAutoModelForTokenClassification

    @contextmanager
    def inference_mode():
        yield

    fake_torch = types.ModuleType("torch")
    fake_torch.float32 = "float32"
    fake_torch.bfloat16 = "bfloat16"
    fake_torch.float16 = "float16"
    fake_torch.inference_mode = inference_mode
    fake_torch.cuda = SimpleNamespace(is_available=lambda: False, empty_cache=lambda: None)

    monkeypatch.setitem(sys.modules, "transformers", fake_transformers)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setattr(qwen, "check_cancel", lambda: None)
    return events


def test_fourier_native_transformers_session_pins_revision_on_hub_and_skips_locally(monkeypatch, tmp_path):
    monkeypatch.setattr(qwen, "load_key", lambda key: str(tmp_path))
    events = _install_fake_native_transformers(monkeypatch)
    freed = []
    monkeypatch.setattr(qwen, "_free", freed.append)
    monkeypatch.setattr(qwen, "fetch_model", lambda repo_id, revision: f"{repo_id}@{revision}")

    with qwen.asr_session("transformers", "oruk/oruk-fourier-2b") as run:
        assert run(CLIPS[0], "English", 64) == ("English", "Hello, Fourier.")
        assert run(CLIPS[0], None) == ("English", "Hello, Fourier.")

    pinned = "oruk/oruk-fourier-2b@" + qwen.FOURIER_HF_REVISION
    assert events["processor_loads"] == [(pinned, {})]
    assert events["asr_loads"] == [(pinned, {"dtype": "float32"})]
    assert events["asr_device"] == "cpu" and events["asr_eval"] is True
    assert events["generate"] == [64, qwen.token_budget(1)]
    assert events["last_decode"] == {"shape": (1, 8), "return_format": "parsed"}
    assert freed == ["transformers"]

    # Local _model_cache/oruk-fourier-2b copy must load without Hub revision.
    local_dir = tmp_path / "oruk-fourier-2b"
    local_dir.mkdir()
    (local_dir / "config.json").write_text("{}", encoding="utf-8")
    local_events = _install_fake_native_transformers(
        monkeypatch, parsed_output={"language": None, "transcription": "Forced text."}
    )
    with qwen.asr_session("transformers", "oruk/oruk-fourier-2b") as run:
        assert run(CLIPS[0], "English") == ("English", "Forced text.")
    assert local_events["processor_loads"] == [(str(local_dir.resolve()), {})]
    assert local_events["asr_loads"] == [(str(local_dir.resolve()), {"dtype": "float32"})]


def test_fourier_native_transformers_align_and_transcribe_end_to_end(monkeypatch, tmp_path):
    monkeypatch.setattr(qwen, "load_key", lambda key: {"whisper.language": "en", "model_dir": str(tmp_path)}[key])
    monkeypatch.setattr(qwen, "model_size", lambda requested=None: qwen.FOURIER_MODEL)
    monkeypatch.setattr(qwen, "resolve_engine", lambda requested=None, model=None: "transformers")
    monkeypatch.setattr(qwen, "load_audio_segment", lambda path, start, end: CLIPS[0])
    monkeypatch.setattr(qwen, "trim_speech_windows", lambda raw, windows: windows)
    events = _install_fake_native_transformers(monkeypatch)
    freed = []
    monkeypatch.setattr(qwen, "_free", freed.append)
    monkeypatch.setattr(qwen, "fetch_model", lambda repo_id, revision: repo_id)

    result = qwen.transcribe_audio("raw.wav", "vocal.mp3", 5, 6)

    assert events["asr_loads"][0][0] == "oruk/oruk-fourier-2b"
    assert events["aligner_loads"] == [(qwen.NATIVE_TRANSFORMERS_ALIGNER, {"dtype": "float32"})]
    assert events["align"] == [{"frames": SR, "transcript": "Hello, Fourier.", "language": "English",
                                "return_tensors": "pt"}]
    assert events["last_align_decode"]["timestamp_token_id"] == 999
    assert freed == ["transformers", "transformers"]
    assert result["language"] == "en"
    assert result["segments"][0]["text"] == "Hello, Fourier."
    assert [w["word"] for w in result["segments"][0]["words"]] == ["Hello,", "Fourier."]
    assert cache.valid_result(result)


@pytest.mark.parametrize("size, message", [(qwen.FOURIER_MODEL, "English-only.*'1.7b' or '0.6b'"),
                                           ("1.7b", "every probe clip looped")])
def test_unrecognized_language_error_fits_the_model(monkeypatch, size, message):
    @contextmanager
    def session(engine, repo_id):
        yield None

    def no_language(run, raw, windows):
        raise ValueError("Qwen3-ASR could not determine the language: every probe clip looped")

    monkeypatch.setattr(qwen, "model_size", lambda requested=None: size)
    monkeypatch.setattr(qwen, "resolve_engine", lambda requested=None, model=None: "audiocpp")
    monkeypatch.setattr(qwen, "load_key", lambda key: "auto")
    monkeypatch.setattr(qwen, "load_audio_segment", lambda path, start, end: CLIPS[0])
    monkeypatch.setattr(qwen, "trim_speech_windows", lambda raw, windows: windows)
    monkeypatch.setattr(qwen, "asr_session", session)
    monkeypatch.setattr(qwen, "plan_languages", no_language)

    with pytest.raises(ValueError, match=message):
        qwen.transcribe_audio("raw.wav", "raw.wav", 0, 1)

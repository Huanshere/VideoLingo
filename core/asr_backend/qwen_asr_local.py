"""Local Qwen3-ASR + Qwen3-ForcedAligner backend (default local ASR).

Dual track, like the WhisperX path: Qwen3-ASR transcribes the raw audio, then
Qwen3-ForcedAligner aligns that text against the vocal track (raw audio when
Demucs is off). The result uses WhisperX's segment/word structure so
process_transcription, the ASR cache and dubbing are unchanged.

Engines:
- mlx: Apple Silicon via mlx-audio (8-bit mlx-community weights).
- transformers: Windows / Linux / other Macs via the official qwen-asr package.
- audiocpp: optional, opt-in. A user-run audio.cpp server (GGUF weights) over HTTP;
  the same windows, probes, checks and word mapping run here.
Heavy libraries are imported lazily so this module imports without them.
"""

import base64
import gc
import importlib.metadata
import importlib.util
import io
import math
import platform
import re
import subprocess
import time
import unicodedata
import wave
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from rich import print as rprint
from core.utils import load_key, load_key_or, except_handler, check_cancel
from core.utils.hf_models import fetch_model
from core.asr_backend.speech_edges import trim_speech_windows

SAMPLE_RATE = 16000
# Qwen3-ForcedAligner accepts at most 180 s per call (qwen_asr MAX_FORCE_ALIGN_INPUT_SECONDS).
# ASR uses the same windows so each transcript aligns against exactly its own audio.
WINDOW_SECONDS = 180
# Cut each window at the quietest 100 ms inside its last 30 s.
CUT_SEARCH_SECONDS = 30
MAX_NEW_TOKENS = 2400
# Token budget by clip length, so a looping clip stops early instead of generating a fixed
# maximum. Transcripts: the fastest Chinese/Japanese speech (~8 chars/s, most common
# characters one token, plus punctuation) needs ~6-8 tokens/s, English far less; 13/s is
# 1.6x that, and a 180 s window gets 2372 tokens (the old flat cap was 2048).
TOKENS_PER_SECOND = 13
TOKEN_MARGIN = 32
# Probes only decide the language and give a size reference, so they get a tighter budget:
# 20 s -> 116 tokens (~100-150 CJK chars or ~90 English words). A cut probe only lowers the
# reference used by the checks below, which makes them more lenient, never stricter.
# A looping 20 s probe took 11.1 s at 2048 tokens and 5.7 s at 252 on an M4 (~2.8 s normal).
PROBE_TOKENS_PER_SECOND = 5
PROBE_TOKEN_MARGIN = 16
# Shorter windows are dropped; MLX would otherwise zero-pad anything under its 1 s default.
MIN_WINDOW_SECONDS = 0.1
# audio.cpp's Qwen3 forced aligner rejects a clip of about 115 s or more ("token count exceeds
# max_source_positions"), so that engine uses shorter windows for both ASR and alignment.
AUDIOCPP_WINDOW_SECONDS = 90
AUDIOCPP_URL = "http://127.0.0.1:8080"

# Language detection with whisper.language = auto. Detecting on a whole window let one
# misleading stretch decide it: 1.7B heard a Chinese/English code-switched opening as
# English and looped "Yeah, yeah." for 120 s. Probe short clips spread over the window,
# vote, then transcribe the window with that language forced.
PROBE_SECONDS = 20
PROBES_PER_WINDOW = 3

# Degenerate output: a phrase repeated back to back over at least half of a transcript of
# REPEAT_MIN_CHARS+ letters/digits, or a window transcript shorter than half of what its
# probes (same language) heard. Retry once in RETRY_WINDOW_SECONDS windows, then fail.
REPEAT_MIN_CHARS = 40
REPEAT_COVERAGE = 0.5
PROBE_MIN_CHARS = 30
PROBE_COVERAGE = 0.5
RETRY_WINDOW_SECONDS = 30
RETRY_SEARCH_SECONDS = 10
# Without same-language probes (forced language, or a window voted into another language),
# a transcript under SPARSE_CHARS_PER_SECOND triggers auto-language probes of the window;
# it is degenerate if it has under CROSS_LANGUAGE_COVERAGE of what they heard in any
# language. Normal speech is 4+ chars/s (Chinese) to 10+ letters/s (English), so this costs
# nothing on normal windows; silence/music probes hear nothing and are never flagged.
SPARSE_CHARS_PER_SECOND = 2.0
CROSS_LANGUAGE_COVERAGE = 0.25
# auto: if every probe of the segment looped, probe again with more, shorter clips.
REPROBE_SECONDS = 10
REPROBES_PER_WINDOW = 6
_REPEATED_UNIT = re.compile(r"(.{1,40}?)\1{3,}", re.S)
MAX_WORD_LENGTH = 30  # process_transcription drops longer words

FOURIER_MODEL = "oruk-fourier-2b"
FOURIER_HF_REVISION = "8c2a8871f1304aa2f634da4fb95e24438c4945b9"
NATIVE_TRANSFORMERS_MIN_VERSION = (5, 21)
NATIVE_TRANSFORMERS_ALIGNER = "Qwen/Qwen3-ForcedAligner-0.6B-hf"

MODELS = {
    "mlx": {
        "1.7b": "mlx-community/Qwen3-ASR-1.7B-8bit",
        "0.6b": "mlx-community/Qwen3-ASR-0.6B-8bit",
        "aligner": "mlx-community/Qwen3-ForcedAligner-0.6B-8bit",
    },
    "transformers": {
        "1.7b": "Qwen/Qwen3-ASR-1.7B",
        "0.6b": "Qwen/Qwen3-ASR-0.6B",
        # Native HF Transformers checkpoint (English-only, CC BY-NC 4.0); requires transformers >= 5.21.
        FOURIER_MODEL: "oruk/oruk-fourier-2b",
        "aligner": "Qwen/Qwen3-ForcedAligner-0.6B",
    },
    # Model ids of the user's audio.cpp server config (see docs: "audio.cpp engine").
    "audiocpp": {
        "1.7b": "Qwen3-ASR-1.7B",
        "0.6b": "Qwen3-ASR-0.6B",
        # Optional English-only Oruk Fourier 2B (CC BY-NC 4.0); installed via audio.cpp
        # `oruk_fourier_2b_safetensors` directly from oruk/oruk-fourier-2b.
        FOURIER_MODEL: "Oruk-Fourier-2B",
        "aligner": "Qwen3-ForcedAligner-0.6B",
    },
}

# ISO 639-1 (whisper.language / detected_language) <-> Qwen3-ASR language names.
ISO_TO_QWEN = {
    "zh": "Chinese", "en": "English", "yue": "Cantonese", "ar": "Arabic", "de": "German",
    "fr": "French", "es": "Spanish", "pt": "Portuguese", "id": "Indonesian", "it": "Italian",
    "ko": "Korean", "ru": "Russian", "th": "Thai", "vi": "Vietnamese", "ja": "Japanese",
    "tr": "Turkish", "hi": "Hindi", "ms": "Malay", "nl": "Dutch", "sv": "Swedish",
    "da": "Danish", "fi": "Finnish", "pl": "Polish", "cs": "Czech", "fil": "Filipino",
    "fa": "Persian", "el": "Greek", "ro": "Romanian", "hu": "Hungarian", "mk": "Macedonian",
}
QWEN_TO_ISO = {name: code for code, name in ISO_TO_QWEN.items()}
# Downstream splitting/joining only knows "zh"; Cantonese is written in Chinese characters.
QWEN_TO_ISO["Cantonese"] = "zh"


# ------------------------------------------------------------------
# Configuration
# ------------------------------------------------------------------

def _apple_silicon():
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def _installed(module):
    return importlib.util.find_spec(module) is not None


def _transformers_version():
    try:
        return importlib.metadata.version("transformers")
    except importlib.metadata.PackageNotFoundError:
        return None


def _version_at_least(version_text, minimum):
    if not version_text:
        return False
    parts = [int(part) for part in re.findall(r"\d+", str(version_text))[:len(minimum)]]
    while len(parts) < len(minimum):
        parts.append(0)
    return tuple(parts) >= minimum


def model_size(requested=None):
    size = str(requested or load_key_or("whisper.qwen_model", "1.7b")).lower()
    if size not in ("1.7b", "0.6b", FOURIER_MODEL):
        raise ValueError(f"whisper.qwen_model must be '1.7b', '0.6b' or '{FOURIER_MODEL}', got {size!r}")
    return size


def resolve_engine(requested=None, model=None):
    """auto -> MLX on Apple Silicon (qwen-asr only if it is what this environment has), else transformers.

    audiocpp is never chosen automatically: it needs an audio.cpp server the user runs.
    oruk-fourier-2b supports audiocpp (cross-platform) or native transformers >= 5.21 (never mlx).
    """
    engine = str(requested or load_key_or("whisper.qwen_engine", "auto")).lower()
    if engine not in ("auto", "mlx", "transformers", "audiocpp"):
        raise ValueError(f"whisper.qwen_engine must be 'auto', 'mlx', 'transformers' or 'audiocpp', got {engine!r}")
    if model is None and requested is None:
        model = str(load_key_or("whisper.qwen_model", "1.7b")).lower()
    elif model is not None:
        model = model_size(model)
    if engine == "audiocpp":
        return engine
    if model == FOURIER_MODEL:
        if engine == "mlx":
            raise ValueError(
                "Oruk Fourier 2B is not supported by the 'mlx' engine (mlx-audio expects legacy "
                "thinker_config weights). Set whisper.qwen_engine to 'audiocpp' (cross-platform) "
                "or 'transformers' (requires transformers >= 5.21 and torch)."
            )
        # Never auto-select mlx or audiocpp for Fourier; native transformers requires >= 5.21 + torch.
        min_ver = ".".join(str(part) for part in NATIVE_TRANSFORMERS_MIN_VERSION)
        installed_ver = _transformers_version()
        if not _version_at_least(installed_ver, NATIVE_TRANSFORMERS_MIN_VERSION) or not _installed("torch"):
            found = f"transformers {installed_ver}" if installed_ver else "transformers not installed"
            if not _installed("torch"):
                found += ", torch not installed"
            raise ImportError(
                f"Oruk Fourier 2B on the 'transformers' engine needs transformers >= {min_ver} and torch "
                f"(found {found}). Windows/Linux default installs pin qwen-asr 0.0.6 (transformers < 5); "
                "use whisper.qwen_engine: 'audiocpp' or run Fourier in a separate environment with "
                f"transformers >= {min_ver}."
            )
        return "transformers"
    if engine == "auto":
        # Apple Silicon requirements install mlx-audio, not qwen-asr; point a broken install back to it.
        mlx = _apple_silicon() and (_installed("mlx_audio") or not _installed("qwen_asr"))
        engine = "mlx" if mlx else "transformers"
    module = "mlx_audio" if engine == "mlx" else "qwen_asr"
    if not _installed(module):
        package = "mlx-audio" if engine == "mlx" else "qwen-asr"
        raise ImportError(
            f"Qwen ASR engine '{engine}' needs the '{package}' package. Rerun `python installer.py`. "
            "To use WhisperX instead, see docs/pages/docs/whisperx-manual.en-US.md, "
            "then set whisper.backend to whisperx."
        )
    return engine


def _model_source(repo_id):
    """Folder of the model: a copy in model_dir (e.g. _model_cache/Qwen3-ASR-1.7B), else the HF cache, else a download."""
    local = Path(load_key("model_dir")) / repo_id.split("/")[-1]
    if (local / "config.json").is_file():
        rprint(f"[green]Using local Qwen model: {local.resolve()}[/green]")
        return str(local.resolve())
    fourier = repo_id == MODELS["transformers"][FOURIER_MODEL]
    return fetch_model(repo_id, revision=FOURIER_HF_REVISION if fourier else None)


def qwen_language(language, model=None):
    """Map whisper.language to a Qwen language name; None lets Qwen detect it."""
    if not language or language == "auto":
        return None
    if language not in ISO_TO_QWEN:
        raise ValueError(f"Qwen3-ASR does not support language '{language}'. Supported: {sorted(ISO_TO_QWEN)}")
    mapped = ISO_TO_QWEN[language]
    if model == FOURIER_MODEL and mapped != "English":
        raise ValueError(
            f"Oruk Fourier 2B is English-only and does not support language '{language}'. "
            "Set whisper.language to 'en' (or 'auto'), or switch whisper.qwen_model to '1.7b' or '0.6b'."
        )
    return mapped


def primary_language(name):
    """Qwen may report 'Chinese,English' for code-switched audio; the first language is primary.

    Returns the supported Qwen language name, or None.
    """
    first = (name or "").split(",")[0].strip()
    first = first[:1].upper() + first[1:].lower()
    return first if first in QWEN_TO_ISO else None


def iso_language(name):
    return QWEN_TO_ISO.get(primary_language(name))


# ------------------------------------------------------------------
# Audio
# ------------------------------------------------------------------

def load_audio_segment(path, start, end):
    """Decode [start, end) to 16 kHz mono float32 with the FFmpeg CLI.

    librosa.load deadlocks inside Streamlit's ScriptRunner thread (see whisperX_local).
    """
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-i", str(path),
           "-t", str(end - start), "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1"]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode:
        stderr = proc.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"FFmpeg could not decode {path} ({start}-{end}s): {stderr or f'exit code {proc.returncode}'}")
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def match_length(wav, length):
    """Trim or zero-pad so the vocal track shares the raw track's sample indices.

    demucs_vl writes stems that start sample-aligned with raw.mp3 (FFmpeg decode and
    encode, so MP3 encoder delay is trimmed); only the decoded tail length can differ.
    """
    if len(wav) >= length:
        return wav[:length]
    return np.concatenate([wav, np.zeros(length - len(wav), dtype=wav.dtype)])


def split_windows(wav, sr=SAMPLE_RATE, window_seconds=WINDOW_SECONDS, search_seconds=CUT_SEARCH_SECONDS):
    """Split samples into contiguous (start, end) windows of at most window_seconds, cut at low energy."""
    total, max_len = len(wav), int(window_seconds * sr)
    search, frame = int(search_seconds * sr), max(1, int(0.1 * sr))
    windows, start = [], 0
    while total - start > max_len:
        right = start + max_len
        left = max(start + 1, right - search)
        energy = np.convolve(np.abs(wav[left:right]), np.ones(frame, dtype=np.float32), mode="valid")
        cut = left + int(np.argmin(energy)) + frame // 2 if len(energy) else right
        windows.append((start, cut))
        start = cut
    windows.append((start, total))
    return windows


# ------------------------------------------------------------------
# Language probes and degenerate output
# ------------------------------------------------------------------

def probe_ranges(length, sr=SAMPLE_RATE, probe_seconds=PROBE_SECONDS, count=PROBES_PER_WINDOW):
    """Up to `count` probe clips of probe_seconds spread evenly over a window of `length` samples."""
    probe = int(probe_seconds * sr)
    if length <= probe * 3 // 2:
        return [(0, length)]
    count = max(1, min(count, length // probe))
    ranges = []
    for i in range(count):
        center = int((i + 0.5) * length / count)
        a = min(max(0, center - probe // 2), length - probe)
        ranges.append((a, a + probe))
    return ranges


def _normalized(text):
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def is_repetitive(text):
    """A unit of 1-40 letters/digits repeated 4+ times in a row covers half the transcript."""
    norm = _normalized(text)
    if len(norm) < REPEAT_MIN_CHARS:
        return False
    longest = max((m.end() - m.start() for m in _REPEATED_UNIT.finditer(norm)), default=0)
    return longest >= REPEAT_COVERAGE * len(norm)


def degeneration(text, heard=()):
    """Why a window transcript looks degenerate, or None.

    `heard` are probe transcripts of clips inside the window in the same language; the full
    window must contain at least that speech. Silence or music-only probes hear nothing, so
    windows like that are never flagged for being short.
    """
    if is_repetitive(text):
        return "the same phrase repeats over most of the transcript"
    reference = sum(len(_normalized(t)) for t in heard)
    length = len(_normalized(text))
    if reference >= PROBE_MIN_CHARS and length < PROBE_COVERAGE * reference:
        return f"only {length} letters/digits, while shorter probe clips of it had {reference}"
    return None


def _vote(probes):
    """Most frequent probe language; ties go to the language with more recognized text."""
    if not probes:
        return None
    counts, amount = Counter(), Counter()
    for name, text in probes:
        counts[name] += 1
        amount[name] += len(_normalized(text))
    return max(counts, key=lambda name: (counts[name], amount[name]))


def token_budget(seconds):
    return min(MAX_NEW_TOKENS, TOKEN_MARGIN + math.ceil(seconds * TOKENS_PER_SECOND))


def probe_token_budget(seconds):
    return min(token_budget(seconds), PROBE_TOKEN_MARGIN + math.ceil(seconds * PROBE_TOKENS_PER_SECOND))


def probe_window(run, raw, a, b, seconds=PROBE_SECONDS, count=PROBES_PER_WINDOW):
    """Auto-language probe clips of raw[a:b] -> ([(language, text)] usable for voting, rejected count)."""
    probes, rejected = [], 0
    for pa, pb in probe_ranges(b - a, probe_seconds=seconds, count=count):
        lang, text = run(raw[a + pa:a + pb], None, probe_token_budget((pb - pa) / SAMPLE_RATE))
        name = primary_language(lang)
        if not text:
            continue
        # A looping probe says nothing reliable about the language.
        if name and not is_repetitive(text):
            probes.append((name, text))
        else:
            rejected += 1
    return probes, rejected


def plan_languages(run, raw, windows):
    """auto: [(language or None, [(language, probe text)])] per window from probe votes."""
    per_window, rejected = [], 0
    for a, b in windows:
        probes, bad = probe_window(run, raw, a, b)
        per_window.append(probes)
        rejected += bad
    overall = _vote([probe for probes in per_window for probe in probes])
    if overall is None and rejected:
        # Speech was heard but every probe looped or had no supported language: listening
        # without a language would repeat the failure, so try more, shorter clips first.
        rprint(f"[yellow]⚠️ All {rejected} language probe(s) were unusable; probing again with "
               f"{REPROBE_SECONDS} s clips...[/yellow]")
        per_window = [probe_window(run, raw, a, b, REPROBE_SECONDS, REPROBES_PER_WINDOW)[0] for a, b in windows]
        overall = _vote([probe for probes in per_window for probe in probes])
        if overall is None:
            raise ValueError("Qwen3-ASR could not determine the language: every probe clip looped or "
                             "returned an unsupported language. Set the recognition language explicitly.")
    plan = []
    for (a, b), probes in zip(windows, per_window):
        # A window whose probes heard nothing (e.g. music) follows the rest of the segment.
        language = _vote(probes) or overall
        votes = ", ".join(f"{name}×{n}" for name, n in Counter(name for name, _ in probes).items()) or "none"
        rprint(f"[cyan]🌐 {a / SAMPLE_RATE:.1f}-{b / SAMPLE_RATE:.1f}s language: {language or 'auto'} (probes: {votes})[/cyan]")
        plan.append((language, probes))
    return plan


def missed_speech(text, spoken):
    """Transcript far shorter than what auto-language probes heard (any language), or None."""
    reference = sum(len(_normalized(t)) for t in spoken)
    length = len(_normalized(text))
    if reference >= PROBE_MIN_CHARS and length < CROSS_LANGUAGE_COVERAGE * reference:
        return f"only {length} letters/digits, while auto-detected probe clips of it had {reference}"
    return None


# Scripts a transcript in each language is written in. Other languages Qwen3-ASR knows use Latin.
EXPECTED_SCRIPTS = {
    "zh": {"Han"}, "yue": {"Han"}, "ja": {"Han", "Kana"}, "ko": {"Hangul"},
    "ru": {"Cyrillic"}, "mk": {"Cyrillic"}, "el": {"Greek"}, "ar": {"Arabic"}, "fa": {"Arabic"},
    "hi": {"Devanagari"}, "th": {"Thai"},
}
_SCRIPT_PREFIXES = (("CJK", "Han"), ("IDEOGRAPHIC", "Han"), ("HIRAGANA", "Kana"), ("KATAKANA", "Kana"),
                    ("HALFWIDTH KATAKANA", "Kana"), ("HANGUL", "Hangul"), ("HALFWIDTH HANGUL", "Hangul"),
                    ("LATIN", "Latin"), ("FULLWIDTH LATIN", "Latin"), ("CYRILLIC", "Cyrillic"), ("GREEK", "Greek"),
                    ("ARABIC", "Arabic"), ("DEVANAGARI", "Devanagari"), ("THAI", "Thai"))
# One CJK character is about a syllable, roughly three Latin letters.
_SCRIPT_WEIGHT = {"Han": 3, "Kana": 3, "Hangul": 3}
# Conservative: only near-total mismatches, on enough text. zh with plenty of English words,
# en with a few CJK names, or ja written with many kanji stay well inside these limits.
SCRIPT_MIN_WEIGHT = 100
SCRIPT_MIN_SHARE = 0.2      # expected scripts must be at least 20% of the weighted letters
JA_MIN_KANA_SHARE = 0.05    # Japanese without kana (<5% of CJK letters) is Chinese
ZH_MAX_KANA_SHARE = 0.2     # "Chinese" with over 20% kana is Japanese
# Per-window check right after each forced window (fail on the first window instead of after
# the whole segment). A single window can legitimately be mostly another script (an English
# clip inside a Chinese video), so it only fails on near-total mismatches with plenty of text.
WINDOW_SCRIPT_LIMITS = {"min_weight": 300, "min_share": 0.05, "ja_min_kana": 0.02, "zh_max_kana": 0.5}


def script_counts(text):
    counts = Counter()
    for char in text or "":
        if not char.isalpha():
            continue
        try:
            name = unicodedata.name(char)
        except ValueError:
            continue
        for prefix, script in _SCRIPT_PREFIXES:
            if name.startswith(prefix):
                counts[script] += 1
                break
        else:
            counts["Other"] += 1
    return counts


def script_mismatch(text, iso, min_weight=SCRIPT_MIN_WEIGHT, min_share=SCRIPT_MIN_SHARE,
                    ja_min_kana=JA_MIN_KANA_SHARE, zh_max_kana=ZH_MAX_KANA_SHARE):
    """Why a transcript's writing system does not fit the selected language, or None (text only)."""
    counts = script_counts(text)
    weighted = {script: n * _SCRIPT_WEIGHT.get(script, 1) for script, n in counts.items()}
    total = sum(weighted.values())
    if total < min_weight:
        return None
    expected = EXPECTED_SCRIPTS.get(iso, {"Latin"})
    share = sum(weighted.get(script, 0) for script in expected) / total
    dominant = max(weighted, key=weighted.get)
    if share < min_share:
        return f"{1 - share:.0%} of the letters are not in the expected script ({dominant} text)"
    cjk = counts["Han"] + counts["Kana"]
    if cjk * 3 >= min_weight:
        kana = counts["Kana"] / cjk
        if iso == "ja" and kana < ja_min_kana:
            return f"only {kana:.0%} kana among the CJK characters (Chinese text)"
        if iso in ("zh", "yue") and kana > zh_max_kana:
            return f"{kana:.0%} kana among the CJK characters (Japanese text)"
    return None


def probe_mismatch(probes, language):
    """The language auto-detected probes heard instead of the selected one, or None."""
    reference = sum(len(_normalized(text)) for _, text in probes)
    if reference < PROBE_MIN_CHARS or any(iso_language(name) == iso_language(language) for name, _ in probes):
        return None
    return _vote(probes)


def language_mismatch_error(span, language, reason):
    # auto cannot help with an English-only model
    advice = ("Oruk Fourier 2B is English-only: set whisper.qwen_model to '1.7b' or '0.6b'."
              if model_size() == FOURIER_MODEL else "Use auto, or switch the Qwen3-ASR model size.")
    return ValueError(
        f"Qwen3-ASR output for {span}: the selected recognition language ({language}) may not match the audio "
        f"({reason}). {advice}")


def transcribe_window(run, raw, a, b, language, probes=None, offset=0.0, forced=False):
    """[(start, end, language, text)] for one window; retries shorter windows if degenerate.

    probes: auto-mode probe results for this window, or None (forced language) to probe
    lazily, only if the transcript is suspiciously sparse.
    """
    heard = [text for name, text in probes or () if name == language]
    seconds = (b - a) / SAMPLE_RATE
    listened = probes  # auto: the window's probes; forced: run lazily, only for suspicious output

    def listen():
        nonlocal listened
        if listened is None:
            listened = probe_window(run, raw, a, b)[0]
        return listened

    def check(text):
        reason = degeneration(text, heard)
        if reason or len(_normalized(text)) >= SPARSE_CHARS_PER_SECOND * seconds:
            return reason
        return missed_speech(text, [t for _, t in listen()])

    lang, text = run(raw[a:b], language)
    reason = check(text)
    if not reason:
        return [(a, b, lang, text)]
    span = f"{offset + a / SAMPLE_RATE:.1f}-{offset + b / SAMPLE_RATE:.1f}s"
    if forced:
        # A shorter retry can "succeed" in another language (1.7B forced to English wrote correct
        # Chinese in 60 s windows), which would then be aligned and split as the wrong language.
        # The probes (already run for sparse output; run now for loops) say what the audio is.
        heard_instead = probe_mismatch(listen(), language)
        if heard_instead:
            raise language_mismatch_error(
                span, language, f"{reason}; the probe clips sound like {heard_instead}")
    retry_seconds, search_seconds = RETRY_WINDOW_SECONDS, RETRY_SEARCH_SECONDS
    if 2 * MIN_WINDOW_SECONDS <= seconds <= retry_seconds:
        search_seconds = max(MIN_WINDOW_SECONDS, seconds / 4)
        retry_seconds = (seconds + search_seconds) / 2
    rprint(f"[yellow]⚠️ Qwen3-ASR output for {span} looks degenerate ({reason}); "
           f"retrying in windows of up to {retry_seconds:.2f} s...[/yellow]")
    pieces = []
    parts = split_windows(raw[a:b], window_seconds=retry_seconds, search_seconds=search_seconds)
    for sa, sb in parts:
        if sb - sa >= int(MIN_WINDOW_SECONDS * SAMPLE_RATE):
            sub_lang, sub_text = run(raw[a + sa:a + sb], language)
            reason = degeneration(sub_text)
            # A good neighbouring piece can hide a lost stretch of speech (#653).
            # A sparse retry can be genuine silence or a few words. Compare it with
            # probes of that piece only, using the same threshold as the full window.
            normalized = _normalized(sub_text)
            if not reason and (normalized in ("", "none") or
                               len(normalized) < SPARSE_CHARS_PER_SECOND * (sb - sa) / SAMPLE_RATE):
                local, _ = probe_window(run, raw, a + sa, a + sb, REPROBE_SECONDS)
                same_language = [text for name, text in local if name == language]
                reason = (degeneration(sub_text, same_language)
                          or missed_speech(sub_text, [text for _, text in local]))
            if reason:
                break
            pieces.append((a + sa, a + sb, sub_lang, sub_text))
    else:
        reason = check(" ".join(t for *_, t in pieces))
    if reason:
        if forced:
            advice = (f"The selected recognition language ({language}) may not match the audio: "
                      "try auto, or the other Qwen3-ASR model size.")
        else:
            advice = ("Set the recognition language explicitly instead of auto, try the other "
                      "Qwen3-ASR model size, or check the audio.")
        raise ValueError(f"Qwen3-ASR output for {span} is still degenerate after retrying ({reason}). {advice}")
    return pieces


# ------------------------------------------------------------------
# Words: restore punctuation that the aligner strips
# ------------------------------------------------------------------

def _is_token_char(ch):
    # Qwen3ForceAlignProcessor keeps letters, numbers and apostrophes only.
    return ch == "'" or unicodedata.category(ch)[0] in "LN"


def attach_words(text, items, offset=0.0, limit=None):
    """Map aligner tokens back onto the ASR text so words keep punctuation.

    Aligner tokens are ordered subsequences of the text with punctuation removed
    ("U.S.," -> "US"); each word takes its token's span plus adjacent punctuation,
    e.g. "Hello, world." -> ["Hello,", "world."], "你好，世界。" -> ["你", "好，", "世", "界。"].
    Times are clamped to [0, limit] (the clip length): text longer than the audio, e.g. a
    window the model translated, made the aligner return times past the end of the audio.
    """
    def clamp(value):
        value = max(0.0, float(value))
        return min(value, limit) if limit is not None else value

    # Nagisa normalizes Japanese tokens (e.g. ＡＩ -> AI, ｶﾞ -> ガ).
    # Match compatibility-decomposed characters, retaining their original offsets.
    # NFKD also lets a composed kana match a half-width base + voiced mark.
    normalized, original_ends = [], []
    for index, char in enumerate(text):
        part = unicodedata.normalize("NFKD", char)
        normalized.extend(part)
        original_ends.extend([index + 1] * len(part))
    words, pos, cursor, n = [], 0, 0, len(text)
    for token, start, end in items:
        if not token:
            continue
        k = cursor
        for ch in unicodedata.normalize("NFKD", token):
            while k < len(normalized) and normalized[k] != ch:
                k += 1
            if k >= len(normalized):
                break
            k += 1
        else:
            cursor = k
            j = original_ends[k - 1]
            if j <= pos and words:
                # One compatibility character can expand to several aligner tokens
                # (㍿ -> 株式 + 会社). Emit it once, covering all their timestamps.
                words[-1]["end"] = max(words[-1]["end"], round(offset + clamp(end), 3))
                continue
            while j < n and not text[j].isspace() and not _is_token_char(text[j]):
                j += 1
            surface = text[pos:j].strip()
            pos = j
            if len(surface) > MAX_WORD_LENGTH:
                surface = token
            start, end = clamp(start), clamp(end)
            words.append({"word": surface, "start": round(offset + start, 3),
                          "end": round(offset + max(start, end), 3)})
            continue
        # Token not found in order (should not happen); keep its bare text without consuming the transcript.
        start, end = clamp(start), clamp(end)
        words.append({"word": token, "start": round(offset + start, 3), "end": round(offset + max(start, end), 3)})
    if words and pos < n:
        # Trailing punctuation left after the last token (e.g. closing quotes).
        tail = text[pos:].strip()
        if tail and len(words[-1]["word"] + tail) <= MAX_WORD_LENGTH:
            words[-1]["word"] += tail
    return words


# ------------------------------------------------------------------
# Engines
# ------------------------------------------------------------------

def _free(engine):
    if engine == "audiocpp":
        return  # the audio.cpp server owns its models
    gc.collect()
    try:
        if engine == "mlx":
            import mlx.core as mx
            mx.clear_cache()
        else:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
    except ImportError:
        pass  # the engine never loaded; keep the original error visible


def _torch_device():
    import torch
    if torch.cuda.is_available():
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        return "cuda:0", dtype
    return "cpu", torch.float32


def _wav_base64(clip):
    """16 kHz mono float32 samples -> base64 PCM16 WAV for an audio.cpp request."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(SAMPLE_RATE)
        stream.writeframes((np.clip(clip, -1.0, 1.0) * 32767).astype("<i2").tobytes())
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _audiocpp(model, request, url=None):
    """POST one request to the audio.cpp server's generic task route and return its JSON result."""
    import requests
    check_cancel()
    url = str(load_key_or("whisper.audiocpp_url", AUDIOCPP_URL) if url is None else url).rstrip("/")
    try:
        response = requests.post(f"{url}/v1/tasks/run", json={"model": model, "request": request}, timeout=600)
    except requests.Timeout as error:
        raise RuntimeError(f"audio.cpp model '{model}' timed out. Check that the audio.cpp server is running "
                           f"and reachable at {url}, and consider raising the request timeout (currently 600s).") from error
    except requests.ConnectionError as error:
        raise RuntimeError(f"The audio.cpp server is not reachable at {url}. Start audiocpp_server with the "
                           "Qwen3 models in its config, or set whisper.qwen_engine to auto.") from error
    if not response.ok:
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = response.text[:300]
        raise RuntimeError(f"audio.cpp model '{model}' failed (HTTP {response.status_code}): {message}")
    try:
        return response.json()
    except ValueError as error:
        raise RuntimeError(f"audio.cpp model '{model}' returned malformed JSON.") from error


@contextmanager
def asr_session(engine, repo_id, *, audiocpp_url=None):
    """Load Qwen3-ASR once and yield run(clip, qwen_language or None, max_tokens=None) -> (language, text)."""
    if engine == "audiocpp":
        def run(clip, language, max_tokens=None):
            # One window per call: VideoLingo windows the audio, so audio.cpp must not re-chunk it.
            request = {"audio_base64": _wav_base64(clip), "audio_chunk_mode": "none",
                       "max_tokens": max_tokens or token_budget(len(clip) / SAMPLE_RATE)}
            if language:
                request["language"] = language
            out = _audiocpp(repo_id, request, audiocpp_url)
            if not isinstance(out, dict) or not isinstance(out.get("text"), str):
                raise RuntimeError(f"audio.cpp model '{repo_id}' response is missing 'text' (expected a string).")
            return language or out.get("language"), out["text"].strip()
        yield run
        return
    source = _model_source(repo_id)
    model = None
    processor = None
    try:
        if engine == "mlx":
            from mlx_audio.stt.utils import load_model
            model = load_model(source)

            def run(clip, language, max_tokens=None):
                check_cancel()
                out = model.generate(clip, language=language,
                                     max_tokens=max_tokens or token_budget(len(clip) / SAMPLE_RATE),
                                     chunk_duration=WINDOW_SECONDS + 1, min_chunk_duration=MIN_WINDOW_SECONDS)
                detected = language or ",".join(dict.fromkeys(l for l in (out.language or []) if l))
                return detected, out.text.strip()
        elif repo_id == MODELS["transformers"][FOURIER_MODEL]:
            import torch
            from transformers import AutoModelForMultimodalLM, AutoProcessor
            device, dtype = _torch_device()
            rprint(f"[cyan]🎮 Oruk Fourier 2B device:[/cyan] {device}, [cyan]dtype:[/cyan] {dtype}")
            processor = AutoProcessor.from_pretrained(source)
            model = AutoModelForMultimodalLM.from_pretrained(source, dtype=dtype)
            model.to(device).eval()

            def run(clip, language, max_tokens=None):
                check_cancel()
                inputs = processor.apply_transcription_request(
                    audio=clip,
                    language=language,
                    return_tensors="pt",
                )
                inputs = inputs.to(device, dtype)
                with torch.inference_mode():
                    output_ids = model.generate(
                        **inputs,
                        max_new_tokens=max_tokens or token_budget(len(clip) / SAMPLE_RATE),
                    )
                generated_ids = output_ids[:, inputs["input_ids"].shape[1]:]
                parsed = processor.decode(generated_ids, return_format="parsed")
                if isinstance(parsed, list):
                    parsed = parsed[0] if parsed else {}
                if isinstance(parsed, dict):
                    detected = language or parsed.get("language") or ""
                    text = (parsed.get("transcription") or "").strip()
                else:
                    detected = language or ""
                    text = str(parsed).strip()
                return detected, text
        else:
            from qwen_asr import Qwen3ASRModel
            device, dtype = _torch_device()
            rprint(f"[cyan]🎮 Qwen3-ASR device:[/cyan] {device}, [cyan]dtype:[/cyan] {dtype}")
            model = Qwen3ASRModel.from_pretrained(source, dtype=dtype, device_map=device,
                                                  max_inference_batch_size=1, max_new_tokens=MAX_NEW_TOKENS)

            def run(clip, language, max_tokens=None):
                check_cancel()
                # qwen-asr reads this attribute for every generate() call.
                model.max_new_tokens = max_tokens or token_budget(len(clip) / SAMPLE_RATE)
                out = model.transcribe(audio=(clip, SAMPLE_RATE), language=language)[0]
                return language or out.language, out.text.strip()
        yield run
    finally:
        # Release the model even when a window fails, so a retry does not start out of memory.
        del model
        del processor
        _free(engine)


def _transcribe(engine, repo_id, clips, language):
    """Return [(qwen_language_name, text)] per clip."""
    with asr_session(engine, repo_id) as run:
        return [run(clip, language) for clip in clips]


def _align(engine, repo_id, jobs, *, audiocpp_url=None):
    """jobs: [(clip, text, qwen_language)] -> [[(token, start, end)]] relative to each clip."""
    if engine == "audiocpp":
        results = []
        for clip, text, lang in jobs:
            out = _audiocpp(repo_id, {"audio_base64": _wav_base64(clip), "text": text, "language": lang}, audiocpp_url)
            if not isinstance(out, dict) or not isinstance(out.get("words"), list):
                raise RuntimeError(f"audio.cpp model '{repo_id}' response is missing 'words' (expected a list).")
            if text.strip() and not out["words"]:
                raise RuntimeError(f"audio.cpp model '{repo_id}' returned empty 'words' for non-empty text.")
            for w in out["words"]:
                if (not isinstance(w, dict) or not isinstance(w.get("word"), str)
                        or any(type(w.get(field)) not in (int, float) or not math.isfinite(w[field])
                               for field in ("start_sample", "end_sample"))):
                    raise RuntimeError(f"audio.cpp model '{repo_id}' returned a malformed 'words' item "
                                       "(expected word, start_sample and end_sample with numeric samples).")
            results.append([(w["word"], w["start_sample"] / SAMPLE_RATE, w["end_sample"] / SAMPLE_RATE)
                            for w in out["words"]])
        return results
    source = _model_source(repo_id)
    aligner, processor, results = None, None, []
    try:
        if engine == "mlx":
            from mlx_audio.stt.utils import load_model
            aligner = load_model(source)
            align = lambda clip, text, lang: [
                (item.text, item.start_time, item.end_time)
                for item in aligner.generate(clip, text=text, language=lang)
            ]
        elif repo_id == NATIVE_TRANSFORMERS_ALIGNER:
            import torch
            from transformers import AutoModelForTokenClassification, AutoProcessor
            device, dtype = _torch_device()
            processor = AutoProcessor.from_pretrained(source)
            aligner = AutoModelForTokenClassification.from_pretrained(source, dtype=dtype)
            aligner.to(device).eval()

            def align(clip, text, lang):
                inputs, word_lists = processor.prepare_forced_aligner_inputs(
                    audio=clip,
                    transcript=text,
                    language=lang,
                    return_tensors="pt",
                )
                inputs = inputs.to(device, dtype)
                with torch.inference_mode():
                    outputs = aligner(**inputs)
                timestamps = processor.decode_forced_alignment(
                    logits=outputs.logits,
                    input_ids=inputs["input_ids"],
                    word_lists=word_lists,
                    timestamp_token_id=aligner.config.timestamp_token_id,
                )[0]
                return [(item["text"], item["start_time"], item["end_time"]) for item in timestamps]
        else:
            from qwen_asr import Qwen3ForcedAligner
            device, dtype = _torch_device()
            aligner = Qwen3ForcedAligner.from_pretrained(source, dtype=dtype, device_map=device)
            align = lambda clip, text, lang: [
                (item.text, item.start_time, item.end_time)
                for item in aligner.align(audio=(clip, SAMPLE_RATE), text=text, language=lang)[0]
            ]
        for clip, text, lang in jobs:
            check_cancel()
            results.append(align(clip, text, lang))
    finally:
        align = None  # the lambda holds a reference to the aligner
        del aligner
        del processor
        _free(engine)
    return results


# ------------------------------------------------------------------
# Entry point (same signature as whisperX_local.transcribe_audio)
# ------------------------------------------------------------------

@except_handler("Qwen ASR processing error:")
def transcribe_audio(raw_audio_file, vocal_audio_file, start, end, whisper=None):
    """The pipeline passes the resolved settings used to key the transcription cache."""
    if whisper is None:  # standalone callers
        size = model_size()
        engine = resolve_engine(model=size) if size == FOURIER_MODEL else resolve_engine()
        configured = load_key("whisper.language")
    else:
        engine, size = whisper["qwen_engine"], whisper["qwen_model"]
        configured = whisper["language"]
    options = {}
    if engine == "audiocpp" and whisper is not None:
        options["audiocpp_url"] = whisper.get("audiocpp_url") or AUDIOCPP_URL
    models = MODELS[engine]
    forced = qwen_language(configured, model=size) if size == FOURIER_MODEL else qwen_language(configured)
    label = "Oruk Fourier 2B (English, CC BY-NC 4.0)" if size == FOURIER_MODEL else f"Qwen3-ASR {size}"
    rprint(f"[green]▶️ {label} + ForcedAligner ({engine}) for segment {start:.2f}s to {end:.2f}s...[/green]")

    raw = load_audio_segment(raw_audio_file, start, end)
    if vocal_audio_file == raw_audio_file:
        vocal = raw
    else:
        # Windows are cut on the raw track, so the vocal track must use the same sample indices.
        vocal = match_length(load_audio_segment(vocal_audio_file, start, end), len(raw))
    # Drop slivers (< 0.1 s) left by segment boundaries; they carry no speech.
    window_seconds = AUDIOCPP_WINDOW_SECONDS if engine == "audiocpp" else WINDOW_SECONDS
    windows = [(a, b) for a, b in split_windows(raw, window_seconds=window_seconds)
               if b - a >= int(MIN_WINDOW_SECONDS * SAMPLE_RATE)]
    # Aligners can attach opening words to intro music. Bound ASR and alignment
    # to the same conservatively padded speech window, preserving all offsets.
    windows = trim_speech_windows(raw, windows)

    # 1. transcribe raw audio (auto: probe the language first, then force it per window)
    t0 = time.time()
    pieces = []
    with asr_session(engine, models[size], **options) as run:
        try:
            plan = [(forced, None)] * len(windows) if forced else plan_languages(run, raw, windows)
        except ValueError as error:
            if size != FOURIER_MODEL:
                raise
            # The general advice, to set the language, cannot help with an English-only model.
            raise ValueError("Oruk Fourier 2B is English-only and found no usable English speech in this audio. "
                             "For other languages, set whisper.qwen_model to '1.7b' or '0.6b'.") from error
        for (a, b), (language, probes) in zip(windows, plan):
            window = transcribe_window(run, raw, a, b, language, probes, start, forced=bool(forced))
            if forced:
                # Text only, no inference: a clearly wrong language fails on its first window.
                mismatch = script_mismatch(" ".join(text for *_, text in window), configured, **WINDOW_SCRIPT_LIMITS)
                if mismatch:
                    raise language_mismatch_error(
                        f"{start + a / SAMPLE_RATE:.1f}-{start + b / SAMPLE_RATE:.1f}s", forced, mismatch)
            pieces.extend(window)
    rprint(f"[cyan]⏱️ time transcribe:[/cyan] {time.time() - t0:.2f}s")

    if forced:
        # A wrong forced language often transcribes fine in the audio's own language (Korean
        # forced to English stays Korean). Checked on the text only, no extra inference; the
        # whole segment is checked with the looser limits after the per-window checks above.
        mismatch = script_mismatch(" ".join(text for *_, text in pieces), configured)
        if mismatch:
            raise language_mismatch_error(f"{start:.1f}-{end:.1f}s", forced, mismatch)
        detected = configured
    else:
        # Segment language for downstream steps: the language covering the most audio.
        votes = Counter()
        for a, b, lang, text in pieces:
            if text and iso_language(lang):
                votes[iso_language(lang)] += b - a
        detected = max(votes, key=votes.get) if votes else None
        if not detected and any(text for *_, text in pieces):
            raise ValueError("Qwen3-ASR could not detect the language; set the recognition language and retry.")

    # 2. align by vocal audio
    t0 = time.time()
    todo = [(a, b, text, (primary_language(lang) or ISO_TO_QWEN[detected]))
            for a, b, lang, text in pieces if text]
    jobs = [(vocal[a:b], text, lang) for a, b, text, lang in todo]
    aligner_repo = (
        NATIVE_TRANSFORMERS_ALIGNER
        if engine == "transformers" and size == FOURIER_MODEL
        else models["aligner"]
    )
    aligned = _align(engine, aligner_repo, jobs, **options) if jobs else []
    rprint(f"[cyan]⏱️ time align:[/cyan] {time.time() - t0:.2f}s")

    segments = []
    for (a, b, text, _), items in zip(todo, aligned):
        # Windows lie inside the decoded segment, so start + b / SAMPLE_RATE never passes the audio end.
        words = attach_words(text, items, start + a / SAMPLE_RATE, limit=(b - a) / SAMPLE_RATE)
        if words:
            segments.append({"text": text, "start": words[0]["start"],
                             "end": words[-1]["end"], "words": words})
    return {"language": detected, "segments": segments}

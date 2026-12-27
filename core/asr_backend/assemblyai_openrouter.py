"""AssemblyAI Universal speech recognition through OpenRouter's transcription API."""

import base64
import math
import time

import requests
from rich import print as rprint

from core.asr_backend.audio_preprocess import audio_slice_wav
from core.utils import check_cancel, get_joiner, load_key, load_key_or
from core.utils.openrouter import OPENROUTER_BASE_URL, OPENROUTER_HEADERS

URL = f"{OPENROUTER_BASE_URL}/audio/transcriptions"
DEFAULT_MODEL = "assemblyai/universal-3-5-pro"
CACHE_IDENTITY = "openrouter:verbose_json:word:v1"
# One request takes about 120 seconds of audio. split_audio cuts at a pause at most
# SPLIT_WINDOW seconds after SPLIT_TARGET, so every clip stays below that.
SPLIT_TARGET, SPLIT_WINDOW = 100, 15
ATTEMPTS = 3
RETRY_STATUS = {408, 429}


def configured_model(whisper=None):
    model = whisper.get("assemblyai_model") if whisper is not None else load_key_or("whisper.assemblyai_model", "")
    model = str(model or "").strip() or DEFAULT_MODEL
    if not model.startswith("assemblyai/"):
        raise ValueError(f"whisper.assemblyai_model must be an AssemblyAI model of OpenRouter, got {model!r}")
    return model


def configured_key():
    """The OpenRouter key of this backend. Keys of other services are never sent to OpenRouter."""
    key = str(load_key_or("whisper.openrouter_api_key", "") or "").strip()
    if not key or key.lower().startswith(("your_", "your ")):
        raise ValueError("Set whisper.openrouter_api_key before using AssemblyAI via OpenRouter")
    return key


def configured_language():
    """The recognition language, which has to be one this backend can time word by word."""
    language = str(load_key("whisper.language") or "").strip()
    if not language or language == "auto":
        raise ValueError("AssemblyAI via OpenRouter does not report the language it heard. "
                         "Select the recognition language instead of auto")
    if get_joiner(language) == "":
        # Chinese and Japanese come back as one "word" per clip, so there is no timing to cut subtitles with.
        raise ValueError(f"AssemblyAI via OpenRouter has no word timestamps for '{language}'. "
                         "Select another recognition runtime for this language")
    return language


def to_whisper(result, offset, duration, language):
    """OpenRouter's words in the shared ASR result format, on the timeline of the whole audio."""
    words = [word for word in result.get("words") or [] if str(word.get("word") or word.get("text") or "").strip()]
    text = str(result.get("text") or "").strip()
    if text and not words:
        raise ValueError("AssemblyAI returned text without word timestamps")
    if any(word.get("start") is None or word.get("end") is None for word in words):
        raise ValueError("AssemblyAI returned a word without a timestamp")
    # OpenRouter reports seconds. Accept the provider's integer millisecond format
    # only with clear evidence; one slightly late timestamp must not shrink a clip.
    times = [w[field] for w in words for field in ("start", "end")]
    if any(type(t) not in (int, float) or not math.isfinite(t) or t < 0 for t in times):
        raise ValueError("Invalid AssemblyAI timestamp")
    last = max(times, default=0)
    scale = 1000 if last >= max(100, duration * 2) and all(float(t).is_integer() for t in times) else 1
    if (last / scale > duration + 0.1 or any(w['end'] < w['start'] for w in words)
            or any(b['start'] < a['start'] for a, b in zip(words, words[1:]))):
        raise ValueError("AssemblyAI timestamps out of order or outside the clip")
    words = [{"word": str(word.get("word") or word.get("text")).strip(),
              "start": offset + word["start"] / scale, "end": offset + word["end"] / scale} for word in words]
    segments = [{"text": text or " ".join(word["word"] for word in words), "start": words[0]["start"],
                 "end": words[-1]["end"], "words": words}] if words else []
    return {"segments": segments, "language": language}


def request_transcription(audio, api_key, model, language):
    payload = {
        "model": model,
        "input_audio": {"data": base64.b64encode(audio).decode("ascii"), "format": "wav"},
        "response_format": "verbose_json", "timestamp_granularities": ["word"], "language": language,
    }
    for attempt in range(1, ATTEMPTS + 1):
        check_cancel()
        try:
            response = requests.post(URL, headers={"Authorization": f"Bearer {api_key}", **OPENROUTER_HEADERS},
                                     json=payload, timeout=180)
        except (requests.ConnectionError, requests.Timeout) as error:
            if attempt == ATTEMPTS:
                raise
            reason = type(error).__name__
        else:
            retryable = response.status_code in RETRY_STATUS or response.status_code >= 500
            if response.ok or not retryable or attempt == ATTEMPTS:
                break
            reason = f"HTTP {response.status_code}"
        rprint(f"[yellow]AssemblyAI request failed ({reason}); retrying {attempt}/{ATTEMPTS - 1}[/yellow]")
        time.sleep(5 * attempt)
    if response.status_code == 402:
        raise RuntimeError("The OpenRouter account has no credits left; add some and run again")
    result = response.json() if response.ok else {}
    if not response.ok or result.get("error"):
        detail = str(result.get("error") or response.text)[:500].replace(api_key, "[REDACTED]")
        raise RuntimeError(f"AssemblyAI request failed: HTTP {response.status_code} {detail}")
    return result


def transcribe_audio_assemblyai(raw_audio_path, vocal_audio_path, start=0.0, end=None):
    api_key, model, language = configured_key(), configured_model(), configured_language()
    started = time.time()
    audio = audio_slice_wav(vocal_audio_path, start, end)
    duration = (len(audio) - 44) / 32000  # 16 kHz mono 16-bit WAV
    parsed = to_whisper(request_transcription(audio, api_key, model, language), start or 0.0, duration, language)
    rprint(f"[green]✓ Transcription completed in {time.time() - started:.2f} seconds[/green]")
    return parsed

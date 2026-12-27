"""Whisper models that the optional WhisperX backend can load.

WhisperX runs CTranslate2 conversions. `fetch_models` asks the Hugging Face Hub which ones
exist right now; it runs only when the user clicks the button in the sidebar.
"""

import os
import re

import requests

from core.utils.hf_models import MIRROR, OFFICIAL

SYSTRAN = "Systran/faster-whisper-"
# Names that faster-whisper resolves itself, best first.
BUILT_IN_MODELS = ("large-v3", "large-v2", "medium", "small", "base", "tiny")
# faster_whisper.utils.download_model rejects a name without "/" unless it is in its own table.
SHORT_NAMES = frozenset((*BUILT_IN_MODELS, "large-v1", "medium.en", "small.en", "base.en", "tiny.en"))
REQUIRED_FILES = {"config.json", "model.bin", "tokenizer.json"}
SEARCHES = (
    {"author": "Systran", "search": "whisper"},
    {"filter": "ctranslate2,automatic-speech-recognition", "sort": "downloads", "direction": "-1"},
)


def english_only(name):
    """OpenAI's .en models and the official Distil-Whisper. Others may distil a model for any language."""
    name = name.lower()
    return bool(re.search(r"\.en(?![a-z0-9])", re.split(r"[/\\]", name)[-1])
                or re.fullmatch(r"distil-(small|medium|large).*", name)  # short names of faster-whisper
                or re.match(r"(systran|distil-whisper)/.*distil", name))


def usable(name, language):
    """turbo is rewritten to large-v3 by the backend, so offering it would be misleading."""
    return "turbo" not in name.lower() and (language == "en" or not english_only(name))


def fetch_models(timeout=15):
    """Model names on the Hub, most downloaded first. Raises requests.RequestException."""
    configured = os.environ.get("HF_ENDPOINT")
    if configured:
        return _search(configured.rstrip("/"), timeout)
    try:
        return _search(OFFICIAL, timeout)
    except requests.RequestException:  # blocked in mainland China
        return _search(MIRROR, timeout)


def _search(endpoint, timeout):
    downloads = {}
    for search in SEARCHES:
        response = requests.get(f"{endpoint}/api/models", timeout=timeout,
                                params={**search, "full": "true", "limit": 60})
        response.raise_for_status()
        for model in response.json():
            files = {item.get("rfilename") for item in model.get("siblings") or []}
            if REQUIRED_FILES <= files and "whisper" in model["id"].lower():
                short = model["id"].removeprefix(SYSTRAN)
                name = short if short in SHORT_NAMES else model["id"]
                downloads[name] = model.get("downloads") or 0
    return sorted(downloads, key=downloads.get, reverse=True)


BELLE = 'Huan69/Belle-whisper-large-v3-zh-punct-fasterwhisper'


def effective_model(configured, language):
    """One selection rule for the sidebar, the loader and the transcription cache."""
    if language == 'zh':
        return BELLE
    name = str(configured or 'large-v3')
    return name if usable(name, language) else 'large-v3'


def model_options(configured, language, found=()):
    """Preserve compatible custom identifiers when switching languages."""
    configured = effective_model(configured, language)
    names = [name for name in dict.fromkeys((*BUILT_IN_MODELS, *found)) if usable(name, language)]
    return names if configured in names else [configured, *names]

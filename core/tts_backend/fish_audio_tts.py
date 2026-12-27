import io
import logging
import re
import struct
from pathlib import Path

import pandas as pd
from pydub.exceptions import CouldntDecodeError
import msgpack
import requests
from pydub import AudioSegment

from core.utils import *
from core.utils.models import _AUDIO_REFERS_DIR

logger = logging.getLogger(__name__)
API_URL = "https://api.fish.audio/v1/tts"
DEFAULT_MODEL = "s2.1-pro"
MODES = ("clone", "preset")
VOICE_ID = re.compile(r"[0-9a-f]{32}")
# Fish Audio recommends 10-30 s of clear speech of one speaker as the reference
MIN_REFERENCE_SECONDS = 15
MAX_REFERENCE_SECONDS = 30


def _wav_bytes(audio):
    buffer = io.BytesIO()
    audio.set_channels(1).export(buffer, format="wav")
    return buffer.getvalue()


class ReferenceError(FileNotFoundError):
    """No reliable local clone reference for this cue."""


def stable_reference(task_df, number=None):
    """Use complete clips and their matching transcripts from the target voice."""
    candidates = task_df
    column = next((key for key in ("speaker_id", "speaker") if key in task_df), None)
    if column and (task_df[column].notna().any() or "reference_clean" in task_df):
        target = task_df.loc[task_df.number == number, column]
        if len(target) != 1 or pd.isna(target.iloc[0]):
            raise ReferenceError(f"Uncertain speaker for cue {number}.")
        candidates = task_df[task_df[column] == target.iloc[0]]
        if "speaker_method" in task_df:
            method = task_df.loc[target.index[0], "speaker_method"]
            if method in ("neighbors", "dominant"):
                logger.warning("Cue %s: estimated speaker via %s", number, method)

    if "reference_clean" in candidates:
        candidates = candidates[candidates.reference_clean.eq(True)]
    short = None
    audio, texts = AudioSegment.empty(), []
    for row in candidates.itertuples():
        path = Path(_AUDIO_REFERS_DIR) / f"{row.number}.wav"
        if pd.isna(row.origin) or not str(row.origin).strip():
            continue
        try:
            clip = AudioSegment.from_file(str(path)).set_channels(1)
        except (OSError, CouldntDecodeError, EOFError):
            continue
        if len(clip) < 250 or clip.dBFS < -50 or len(audio) + len(clip) > MAX_REFERENCE_SECONDS * 1000:
            continue
        clip = clip.apply_gain(min(-20 - clip.dBFS, -1 - clip.max_dBFS))
        if len(clip) < 500:
            if column and (short is None or len(clip) > len(short[0])):
                short = (clip, str(row.origin).strip())
            continue
        audio += clip
        texts.append(str(row.origin).strip())
        if len(audio) >= MIN_REFERENCE_SECONDS * 1000:
            break
    if not texts and short:
        logger.warning("Cue %s: using a short same-speaker reference", number)
        return _wav_bytes(short[0]), short[1]
    if not texts:
        raise ReferenceError(f"No usable reference audio for cue {number} in {_AUDIO_REFERS_DIR}")
    return _wav_bytes(audio), " ".join(texts)


def voice_id_of(value):
    """The ID of a voice, from the ID itself or from the address of its page on fish.audio."""
    value = str(value or "").strip()
    found = VOICE_ID.search(value.lower())
    return found.group() if found else value


def _with_length(wav):
    """The WAV is streamed, its header has no real length: write the length into it."""
    data = wav.find(b"data", 12, 200)
    if wav[:4] != b"RIFF" or data < 0:
        return wav
    return (wav[:4] + struct.pack("<I", len(wav) - 8) + wav[8:data + 4]
            + struct.pack("<I", len(wav) - data - 8) + wav[data + 8:])


def fish_audio_tts(text, save_as, number=None, task_df=None):
    settings = load_key("fish_audio")
    mode = settings.get("mode") or "clone"
    if mode not in MODES:
        raise ValueError(f"Invalid Fish Audio mode: {mode}. Please choose from {MODES}")
    api_key = str(settings.get("api_key") or "")
    if not api_key or api_key.startswith("YOUR_"):
        raise ValueError("Fish Audio: the API key is missing (fish_audio.api_key)")
    payload = {"text": text, "format": "wav", "normalize": True, "latency": "normal"}
    if mode == "preset":
        payload["reference_id"] = voice_id_of(settings.get("voice_id"))
        if not payload["reference_id"]:
            raise ValueError("Fish Audio: the mode `preset` needs a voice id (fish_audio.voice_id)")
    else:
        try:
            audio, reference_text = stable_reference(task_df, number)
        except ReferenceError as error:
            # Keep this cue independent of every other speaker's voice.
            preset = voice_id_of(settings.get("voice_id"))
            if VOICE_ID.fullmatch(preset):
                payload["reference_id"] = preset
            logger.warning("Cue %s: using %s voice. %s", number,
                           "preset" if "reference_id" in payload else "default", error)
        else:
            payload["references"] = [{"audio": audio, "text": reference_text}]

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/msgpack",  # JSON cannot carry the reference audio
        "model": settings.get("model") or DEFAULT_MODEL,
    }
    _request(headers, payload, save_as)


@except_handler("Failed to generate audio using Fish Audio", retry=3, delay=1)
def _request(headers, payload, save_as):
    response = requests.post(API_URL, headers=headers, data=msgpack.packb(payload, use_bin_type=True), timeout=180)
    if response.status_code != 200:
        raise ValueError(f"Fish Audio request failed: HTTP {response.status_code} {response.text[:200]}")
    if len(response.content) <= 44:
        raise ValueError(f"Fish Audio request failed: HTTP 200 without audio ({len(response.content)} bytes)")

    Path(save_as).parent.mkdir(parents=True, exist_ok=True)
    with open(save_as, "wb") as f:
        f.write(_with_length(response.content))
    print(f"Audio saved to {save_as}")


if __name__ == "__main__":
    import pandas as pd
    from core.utils.models import _8_1_AUDIO_TASK
    fish_audio_tts("你好，欢迎使用 VideoLingo！", "test.wav", 1, pd.read_excel(_8_1_AUDIO_TASK))

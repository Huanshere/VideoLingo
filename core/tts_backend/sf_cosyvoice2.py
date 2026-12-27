from openai import OpenAI
from pathlib import Path
import base64
import io
import wave
from threading import Lock
from pydub.exceptions import CouldntDecodeError
from core.tts_backend.reference_candidates import reference_candidates
from core.utils.models import _8_1_AUDIO_TASK, _AUDIO_REFERS_DIR
from pydub import AudioSegment
from core.utils import *

# The API answers 400 to a large reference: send mono 24 kHz and no more than 15 s
MAX_REFERENCE_SECONDS = 15
REFERENCE_SAMPLE_RATE = 24000

def prepare_reference(wav_file_path, prompt_text):
    """Returns the reference as base64 WAV within the limits, and the text that is spoken in it."""
    audio = AudioSegment.from_file(wav_file_path)
    audio = audio.set_channels(1).set_frame_rate(REFERENCE_SAMPLE_RATE).set_sample_width(2)
    prompt_text = str(prompt_text)
    limit = MAX_REFERENCE_SECONDS * 1000
    if len(audio) > limit:
        # Keep the share of the text that goes with the audio that is kept
        kept = prompt_text[:int(len(prompt_text) * limit / len(audio))]
        if ' ' in kept and len(kept) < len(prompt_text) and not prompt_text[len(kept)].isspace():
            kept = kept.rsplit(' ', 1)[0]
        prompt_text = kept.strip() or prompt_text
        audio = audio[:limit]
    buffer = io.BytesIO()
    audio.export(buffer, format="wav")
    return base64.b64encode(buffer.getvalue()).decode('utf-8'), prompt_text

_EXTRACTION_LOCK = Lock()
MODEL = "FunAudioLLM/CosyVoice2-0.5B"


def _reference(number, task_df):
    for candidate, origin in reference_candidates(number, task_df):
        check_cancel()
        if not isinstance(origin, str) or not origin.strip():
            continue
        path = Path(_AUDIO_REFERS_DIR) / f"{candidate}.wav"
        if candidate == number and not path.exists() and Path(_8_1_AUDIO_TASK).is_file():
            from core._9_refer_audio import extract_refer_audio_main
            with _EXTRACTION_LOCK:
                check_cancel()
                if not path.exists():
                    try:
                        extract_refer_audio_main()
                    except (OSError, ValueError, RuntimeError) as exc:
                        rprint(f"[yellow]Could not restore reference {number}: {exc}")
        if not path.is_file():
            continue
        try:
            with wave.open(str(path)) as clip:
                frames = clip.getnframes()
                if not frames:
                    continue
                clip.setpos(frames - 1)
                if len(clip.readframes(1)) != clip.getsampwidth() * clip.getnchannels():
                    continue
            return prepare_reference(path, origin)
        except (OSError, EOFError, wave.Error, CouldntDecodeError):
            continue
    return None


@except_handler("Failed to generate audio using SiliconFlow TTS")
def cosyvoice_tts_for_videolingo(text, save_as, number, task_df):
    reference = _reference(number, task_df)
    if reference:
        audio, transcript = reference
        options = {"voice": "", "extra_body": {"references": [
            {"audio": f"data:audio/wav;base64,{audio}", "text": transcript}
        ]}}
    else:
        rprint(f"[yellow]No clean reference for cue {number}, using preset voice")
        options = {"voice": f"{MODEL}:alex"}

    client = OpenAI(api_key=load_key("sf_cosyvoice2.api_key"), base_url="https://api.siliconflow.cn/v1",
                    timeout=180, max_retries=0)
    save_path = Path(save_as)
    save_path.parent.mkdir(parents=True, exist_ok=True)
    check_cancel()
    with client.audio.speech.with_streaming_response.create(
        model=MODEL, input=text, response_format="wav", **options
    ) as response:
        response.stream_to_file(save_path)
    return True

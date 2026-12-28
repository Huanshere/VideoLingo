import io
import wave
from pathlib import Path
import requests
from core.utils import load_key, load_key_or, except_handler
from core.utils.openrouter import OPENROUTER_BASE_URL, is_openrouter_url, openrouter_headers
from core.utils.trustedrouter import TRUSTEDROUTER_BASE_URL, is_trustedrouter_url, trustedrouter_headers

# Any service with the speech endpoint of OpenAI. The defaults are those of OpenLux.
BASE_URL = "https://api.openlux.ai/v1"
MODEL = "gpt-4o-mini-tts"
OPENROUTER_MODEL = "google/gemini-2.5-flash-tts"
OPENROUTER_VOICE = "Kore"
TRUSTEDROUTER_MODEL = "google/gemini-3.8-flash-tts"
TRUSTEDROUTER_VOICE = "Kore"
PRESETS = {OPENROUTER_BASE_URL: "OpenRouter", TRUSTEDROUTER_BASE_URL: "TrustedRouter"}


def resolve_request_config():
    provider = str(load_key_or("openai_tts.provider", "") or "").strip().lower()
    if provider == "openrouter":
        # Keep credentials and endpoint independent of the legacy/custom settings.
        base_url = OPENROUTER_BASE_URL
        model = OPENROUTER_MODEL
        voice = str(load_key_or("openai_tts.openrouter_voice", OPENROUTER_VOICE) or "").strip()
        if voice != OPENROUTER_VOICE:
            raise ValueError("OpenRouter TTS supports only the Kore voice in this preset")
        api_key = str(load_key_or("openai_tts.openrouter_api_key", "") or "").strip()
        if not api_key:
            raise ValueError("Set openai_tts.openrouter_api_key before using OpenRouter TTS")
    elif provider == "trustedrouter":
        base_url = TRUSTEDROUTER_BASE_URL
        model = TRUSTEDROUTER_MODEL
        voice = TRUSTEDROUTER_VOICE
        api_key = str(load_key_or("openai_tts.trustedrouter_api_key", "") or "").strip()
        if not api_key:
            raise ValueError("Set openai_tts.trustedrouter_api_key before using TrustedRouter TTS")
    elif provider in ("", "openlux"):
        base_url = load_key_or("openai_tts.base_url", BASE_URL).rstrip("/")
        if is_openrouter_url(base_url):
            raise ValueError("Select the OpenRouter TTS provider instead of using an OpenRouter base_url")
        if is_trustedrouter_url(base_url):
            raise ValueError("Select the TrustedRouter TTS provider instead of using a TrustedRouter base_url")
        model = load_key_or("openai_tts.model", MODEL)
        voice = load_key("openai_tts.voice")
        api_key = load_key("openai_tts.api_key")
    else:
        raise ValueError("openai_tts.provider must be 'openlux', 'openrouter' or 'trustedrouter'")
    headers = {
        "Authorization": f"Bearer {api_key}",
        **openrouter_headers(base_url),
        **trustedrouter_headers(base_url),
    }
    return base_url, model, voice, headers


# voices: alloy, ash, coral, echo, fable, nova, onyx, sage, shimmer, ...
# refer to: https://platform.openai.com/docs/guides/text-to-speech
@except_handler("Failed to generate audio using OpenAI TTS", retry=3, delay=1)
def openai_tts(text, save_path):
    base_url, model, voice, headers = resolve_request_config()
    payload = {
        "model": model,
        "input": text,
        "voice": voice,
        "response_format": "wav"
    }

    speech_file_path = Path(save_path)
    speech_file_path.parent.mkdir(parents=True, exist_ok=True)

    preset = PRESETS.get(base_url)
    request_options = {"allow_redirects": False, "timeout": 75} if preset else {"timeout": 180}
    response = requests.post(f"{base_url}/audio/speech", headers=headers, json=payload, **request_options)

    if preset:
        if response.status_code != 200:
            raise ValueError(f"{preset} TTS request failed: HTTP {response.status_code}")
        try:
            with wave.open(io.BytesIO(response.content), "rb") as audio:
                if not audio.readframes(1):
                    raise ValueError(f"{preset} TTS returned empty WAV audio")
        except (EOFError, wave.Error) as error:
            raise ValueError(f"{preset} TTS returned invalid WAV audio") from error
    elif response.status_code != 200:
        raise ValueError(f"OpenAI TTS request failed: HTTP {response.status_code} {response.text[:200]}")
    with open(speech_file_path, 'wb') as f:
        f.write(response.content)
    print(f"Audio saved to {speech_file_path}")

if __name__ == "__main__":
    openai_tts("Hi! Welcome to VideoLingo!", "test.wav")

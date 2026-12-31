from functools import partial

from core.utils import *
from core.asr_backend.audio_preprocess import process_transcription, convert_video_to_audio, prepare_audio_for_asr, split_audio, save_results, normalize_audio_volume
from core._1_ytdlp import find_media_file
from core.utils.models import *
from core.asr_backend import transcription_cache as cache
from core.asr_backend.transcript_quality import validate_transcript_quality

def local_backend(whisper):
    """Local ASR backend: "qwen" (default) or "whisperx" (install the packages yourself)."""
    backend = str(whisper.get("backend", "qwen")).lower()
    if backend not in ("qwen", "whisperx"):
        raise ValueError(f"whisper.backend must be 'qwen' or 'whisperx', got {backend!r}")
    return backend

WHISPERX_NOT_INSTALLED = (
    "WhisperX is not installed. "
    "Close VideoLingo and run `uv run start.py --whisperx` in its folder "
    "(details: docs/pages/docs/whisperx-manual.en-US.md), or set whisper.backend to qwen."
)

def prepare_audio(media_file, media_type, demucs):
    """The audio of the input for the recognition and the dubbing. Returns the audio with the voice."""
    if media_type == "video":
        convert_video_to_audio(media_file)
    else:
        prepare_audio_for_asr(media_file)

    # Demucs vocal separation:
    if not demucs:
        return _RAW_AUDIO_FILE
    from importlib.util import find_spec
    if find_spec("demucs") is None:
        raise RuntimeError("Vocal separation is not installed. Turn it off in settings or install Demucs separately.")
    from core.asr_backend.demucs_vl import demucs_audio
    demucs_audio()
    return normalize_audio_volume(_VOCAL_AUDIO_FILE, _VOCAL_AUDIO_FILE, format="mp3")

@check_file_exists(_2_CLEANED_CHUNKS)
def transcribe():
    # Use one snapshot for validation, cache identity and every local clip.
    whisper = dict(load_key("whisper"))
    runtime = whisper["runtime"]
    if runtime not in ("local", "elevenlabs", "mai", "assemblyai"):
        raise ValueError("Select local, elevenlabs, mai or assemblyai for whisper.runtime. The 302.ai WhisperX cloud service has been retired.")
    if runtime == "local" and local_backend(whisper) == "whisperx":
        from importlib.util import find_spec
        if find_spec("whisperx") is None:
            from installer import whisperx_unsupported
            raise RuntimeError(whisperx_unsupported() or WHISPERX_NOT_INSTALLED)
    if runtime == "mai":
        from core.asr_backend.mai_asr import configured_credentials
        configured_credentials()
    if runtime == "assemblyai":
        from core.asr_backend import assemblyai_openrouter
        assemblyai_openrouter.configured_key()
        assemblyai_openrouter.configured_model()
        assemblyai_openrouter.configured_language()
    # 1. prepare audio
    media_file, media_type = find_media_file()
    demucs = load_key("demucs")
    if runtime == "local":
        whisper["backend"] = local_backend(whisper)
        if whisper["backend"] == "qwen":
            from core.asr_backend import qwen_asr_local
            whisper["qwen_model"] = qwen_asr_local.model_size(whisper.get("qwen_model"))
            whisper["qwen_engine"] = qwen_asr_local.resolve_engine(whisper.get("qwen_engine"))
    key = cache.cache_key(media_file, whisper, demucs) if whisper.get("cache", True) else None
    cached = cache.read_result(key, "complete") if key else None
    vocal_audio = prepare_audio(media_file, media_type, demucs)

    # Downstream alignment/dubbing still needs the prepared audio on a cache hit.
    if cached:
        check_cancel()
        update_key("whisper.detected_language", cached["language"])
        df = process_transcription(cached["result"])
        validate_transcript_quality(df, whisper.get("max_repetition_cycles"))
        save_results(df)
        rprint("[green]Reused transcription from the content cache.[/green]")
        return

    # 3. Extract audio
    if runtime == "mai" and str(whisper.get("mai_provider", "azure")).lower() == "openrouter":
        # OpenRouter's upstream has a roughly 60-second processing timeout.
        segments = split_audio(_RAW_AUDIO_FILE, target_len=120, win=15)
    elif runtime == "assemblyai":
        segments = split_audio(_RAW_AUDIO_FILE, target_len=assemblyai_openrouter.SPLIT_TARGET,
                               win=assemblyai_openrouter.SPLIT_WINDOW)
    else:
        segments = split_audio(_RAW_AUDIO_FILE)
    
    # 4. Transcribe audio by clips
    all_results = []
    language = None
    if runtime == "local" and whisper["backend"] == "qwen":
        ts = partial(qwen_asr_local.transcribe_audio, whisper=whisper)
        rprint(f"[cyan]🎤 Transcribing audio with local Qwen3-ASR {whisper['qwen_model']} + ForcedAligner...[/cyan]")
    elif runtime == "local":
        from core.asr_backend.whisperX_local import transcribe_audio
        ts = partial(transcribe_audio, whisper=whisper)  # the sidebar can change the model during a run
        rprint("[cyan]🎤 Transcribing audio with local WhisperX...[/cyan]")
    elif runtime == "elevenlabs":
        from core.asr_backend.elevenlabs_asr import transcribe_audio_elevenlabs as ts
        rprint("[cyan]🎤 Transcribing audio with ElevenLabs API...[/cyan]")
    elif runtime == "mai":
        from core.asr_backend.mai_asr import transcribe_audio_mai as ts, selected_provider
        rprint(f"[cyan]🎤 Transcribing audio with MAI-Transcribe-2 via {selected_provider()}...[/cyan]")
    elif runtime == "assemblyai":
        ts = assemblyai_openrouter.transcribe_audio_assemblyai
        rprint("[cyan]🎤 Transcribing audio with AssemblyAI via OpenRouter...[/cyan]")
    else:
        raise ValueError(f"Unsupported ASR runtime: {runtime}")

    for start, end in segments:
        check_cancel()
        part = f"{start}_{end}"
        cached = cache.read_result(key, part) if key else None
        if cached:
            result = cached["result"]
            language = cached["language"]
        else:
            result = ts(_RAW_AUDIO_FILE, vocal_audio, start, end)
            check_cancel()
            language = whisper["language"] if whisper["language"] != "auto" else result.get("language")
            if key:
                cache.write_result(key, part, result, language)
        if language:
            update_key("whisper.detected_language", language)
        all_results.append(result)
    
    # 5. Combine results
    combined_result = {'segments': []}
    for result in all_results:
        combined_result['segments'].extend(result['segments'])
    
    # 6. Process df
    df = process_transcription(combined_result)
    check_cancel()
    if df.empty:
        # Silence (or a wrong recognition language) yields no words; later steps need at least one.
        raise ValueError("No speech was recognized in the audio. Check the source audio, "
                         "or set the recognition language explicitly and retry.")
    validate_transcript_quality(df, whisper.get("max_repetition_cycles"))
    save_results(df)
    if key:
        cache.write_result(key, "complete", combined_result, language)
        
if __name__ == "__main__":
    transcribe()

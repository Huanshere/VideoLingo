"""Validate cached audio by content (some TTS adapters put MP3 in .wav)."""
import json
import os
import subprocess
import wave

import soundfile as sf


def audio_seconds(path):
    try:
        with open(path, "rb") as handle:
            header = handle.read(12)
            if header.startswith(b"RIFF") and header[8:] == b"WAVE":
                handle.seek(0)
                try:
                    with wave.open(handle) as reader:
                        frames = reader.getnframes()
                        width = reader.getsampwidth() * reader.getnchannels()
                        # Streaming WAVs can declare a placeholder size.
                        if frames != 0xffffffff // width:
                            if frames <= 0:
                                return 0
                            reader.setpos(frames - 1)
                            if len(reader.readframes(1)) != width:
                                return 0
                            return frames / reader.getframerate()
                except wave.Error:
                    pass  # libsndfile also handles float and extensible WAV.
        with sf.SoundFile(path) as audio:
            if audio.frames > 0 and len(audio.read(1)):
                return audio.frames / audio.samplerate
    except (OSError, RuntimeError, ValueError, EOFError, ZeroDivisionError):
        pass
    return 0


def valid_reference(path, row):
    seconds = audio_seconds(path)
    if not seconds:
        return False
    if not hasattr(row, "start_time") or not hasattr(row, "end_time"):
        return True

    def timestamp(value):
        h, m, s = str(value).replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)

    return abs(seconds - (timestamp(row.end_time) - timestamp(row.start_time))) <= .002


def valid_raw(source, target):
    seconds = audio_seconds(target)
    if not seconds:
        return False
    if not os.path.isfile(source):
        return True
    try:
        info = subprocess.run([
            "ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
            "stream=start_time,duration", "-of", "json", str(source)
        ], capture_output=True, text=True, check=True, timeout=30)
        tracks = json.loads(info.stdout)["streams"]
        if len(tracks) == 1:
            track = tracks[0]
            # Extraction pads/trims to presentation zero. Some containers lack duration.
            expected = float(track["duration"]) + float(track.get("start_time", 0))
            return seconds >= expected - .5
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return True


def valid_stems(raw, vocals, background):
    durations = [audio_seconds(p) for p in (raw, vocals, background)]
    return min(durations) > 0 and max(durations) - min(durations) <= .5

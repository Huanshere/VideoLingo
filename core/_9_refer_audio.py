import os
from collections import deque
import numpy as np
from importlib.util import find_spec
from core.audio_cache import valid_reference
from rich.panel import Panel
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from core.utils import *
from core.utils.models import *
import pandas as pd
import soundfile as sf
console = Console()
from core.utils.models import *

def time_to_samples(time_str, sr):
    """Unified time conversion function"""
    h, m, s = time_str.split(':')
    seconds = int(h) * 3600 + int(m) * 60 + float(s.replace(",", "."))
    return round(seconds * sr)


def _clips(source, rows):
    """Decode forward only. Keep blocks shared by overlapping or nested cues."""
    sr = source.samplerate
    spans = sorted((time_to_samples(r.start_time, sr), time_to_samples(r.end_time, sr), r.number)
                   for r in rows)
    blocks = deque()
    cursor = 0
    for start, end, number in spans:
        check_cancel()
        while blocks and blocks[0][0] + len(blocks[0][1]) <= start:
            blocks.popleft()
        while cursor < end:
            check_cancel()
            data = source.read(sr * 10, dtype="float32")
            if not len(data):
                break
            if cursor + len(data) > start:
                blocks.append((cursor, data))
            cursor += len(data)
        parts = [data[max(0, start - offset):end - offset]
                 for offset, data in blocks if offset < end]
        if not parts or end <= start or start < 0:
            rprint(f"[yellow]No source audio for reference {number}[/yellow]")
            continue
        yield number, parts[0] if len(parts) == 1 else np.concatenate(parts)


def _write_clip(data, sr, out_file):
    pending = f"{out_file}.part"  # an interrupted write must not pass for the clip
    sf.write(pending, data, sr, format="WAV")
    os.replace(pending, out_file)

def extract_refer_audio_main():
    if find_spec("demucs") is not None:
        from core.asr_backend.demucs_vl import demucs_audio
        demucs_audio()  # Dubbing normally keeps the original background track.
        reference_audio = _VOCAL_AUDIO_FILE
    else:
        rprint(Panel(
            "Vocal separation is unavailable; using the original audio for references. "
            "Original voice volume will also affect the background sound.",
            title="Info", border_style="yellow",
        ))
        reference_audio = _RAW_AUDIO_FILE
    # An interrupted extraction leaves the later lines without their speaker, so look for every file
    df = pd.read_excel(_8_1_AUDIO_TASK)
    missing = [not valid_reference(os.path.join(_AUDIO_REFERS_DIR, f"{row.number}.wav"), row)
               for row in df.itertuples(index=False)]
    df = df.loc[missing]
    if df.empty:
        rprint(Panel("Reference audio already exists, skipping extraction", title="Info", border_style="blue"))
        return

    # Create output directory
    os.makedirs(_AUDIO_REFERS_DIR, exist_ok=True)
    
    with sf.SoundFile(reference_audio) as source, Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
    ) as progress:
        task = progress.add_task("Extracting audio segments...", total=len(df))
        
        for number, clip in _clips(source, df.itertuples(index=False)):
            out_file = os.path.join(_AUDIO_REFERS_DIR, f"{number}.wav")
            _write_clip(clip, source.samplerate, out_file)
            progress.update(task, advance=1)

    rprint(Panel(f"Audio segments saved to {_AUDIO_REFERS_DIR}", title="Success", border_style="green"))

if __name__ == "__main__":
    extract_refer_audio_main()

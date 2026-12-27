import os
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
    s, ms = s.split(',') if ',' in s else (s, '0')
    seconds = int(h) * 3600 + int(m) * 60 + float(s) + float(ms) / 1000
    return int(seconds * sr)

def extract_audio(audio_data, sr, start_time, end_time, out_file):
    """Simplified audio extraction function"""
    start = time_to_samples(start_time, sr)
    end = time_to_samples(end_time, sr)
    pending = f"{out_file}.part"  # an interrupted write must not pass for the clip
    sf.write(pending, audio_data[start:end], sr, format="WAV")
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
    
    data, sr = sf.read(reference_audio)
    
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
    ) as progress:
        task = progress.add_task("Extracting audio segments...", total=len(df))
        
        for _, row in df.iterrows():
            out_file = os.path.join(_AUDIO_REFERS_DIR, f"{row['number']}.wav")
            extract_audio(data, sr, row['start_time'], row['end_time'], out_file)
            progress.update(task, advance=1)
            
    rprint(Panel(f"Audio segments saved to {_AUDIO_REFERS_DIR}", title="Success", border_style="green"))

if __name__ == "__main__":
    extract_refer_audio_main()

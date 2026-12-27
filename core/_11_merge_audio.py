import os
import numpy as np
import pandas as pd
import soxr
from pydub import AudioSegment
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich.console import Console
from core.utils import *
from core.utils.models import *
from core.utils.srt import format_srt_time
from core.utils.task_literals import parse_task_literal
console = Console()

DUB_VOCAL_FILE = 'output/dub.mp3'

DUB_SUB_FILE = 'output/dub.srt'
DUB_SRC_SUB_FILE = 'output/dub_src.srt'
OUTPUT_FILE_TEMPLATE = f"{_AUDIO_SEGS_DIR}/{{}}.wav"

def load_and_flatten_data(excel_file):
    """Load and flatten Excel data"""
    df = pd.read_excel(excel_file)
    lines = [parse_task_literal(line) for line in df['lines'].tolist()]
    lines = [item for sublist in lines for item in sublist]
    
    new_sub_times = [parse_task_literal(time) for time in df['new_sub_times'].tolist()]
    new_sub_times = [item for sublist in new_sub_times for item in sublist]
    
    return df, lines, new_sub_times

def get_audio_files(df):
    """Generate a list of audio file paths"""
    audios = []
    for index, row in df.iterrows():
        number = row['number']
        line_count = len(parse_task_literal(row['lines']))
        for line_index in range(line_count):
            temp_file = OUTPUT_FILE_TEMPLATE.format(f"{number}_{line_index}")
            audios.append(temp_file)
    return audios

def merge_audio_segments(audios, new_sub_times):
    """Put every line at its subtitle time, even after a low-rate silence placeholder."""
    merged, sample_rate = bytearray(), 16000

    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), BarColumn(), TaskProgressColumn()) as progress:
        merge_task = progress.add_task("🎵 Merging audio segments...", total=len(audios))

        for audio_file, (start_time, _) in zip(audios, new_sub_times):
            check_cancel()
            progress.advance(merge_task)
            if not os.path.exists(audio_file):
                console.print(f"[bold yellow]⚠️  Warning: File {audio_file} does not exist, skipping...[/bold yellow]")
                continue

            segment = AudioSegment.from_file(audio_file)
            segment = segment.set_channels(1).set_sample_width(2)
            samples = np.frombuffer(segment.raw_data, dtype="<i2")
            if segment.frame_rate != sample_rate and samples.size:
                # Filter above Nyquist before downsampling to avoid audible aliases.
                samples = soxr.resample(samples, segment.frame_rate, sample_rate)
            # Counted from the start, so rounding and lines of another length do not add up.
            merged.extend(bytes(max(0, round(start_time * sample_rate) * 2 - len(merged))))
            merged.extend(samples.tobytes())

    return AudioSegment(data=bytes(merged), sample_width=2, frame_rate=sample_rate, channels=1)

def write_srt(path, times, lines):
    with open(path, 'w', encoding='utf-8') as f:
        for i, ((start_time, end_time), line) in enumerate(zip(times, lines), 1):
            start_str = format_srt_time(start_time)
            end_str = format_srt_time(end_time)

            f.write(f"{i}\n")
            f.write(f"{start_str} --> {end_str}\n")
            f.write(f"{line}\n\n")
    rprint(f"[bold green]✅ Subtitle file created: {path}[/bold green]")

def create_srt_subtitle():
    df, lines, new_sub_times = load_and_flatten_data(_8_1_AUDIO_TASK)
    write_srt(DUB_SUB_FILE, new_sub_times, lines)

    # The source lines on the timeline of the dub, for bilingual subtitles in the dubbed video
    if os.path.exists(DUB_SRC_SUB_FILE):
        os.remove(DUB_SRC_SUB_FILE)
    if 'src_lines' in df.columns:
        try:
            src_lines = [line for row in df['src_lines'].tolist() for line in parse_task_literal(row)]
        except (TypeError, ValueError, SyntaxError):
            src_lines = []
        if len(src_lines) == len(lines):
            write_srt(DUB_SRC_SUB_FILE, new_sub_times, src_lines)

def merge_full_audio():
    """Main function: Process the complete audio merging process"""
    console.print("\n[bold cyan]🎬 Starting audio merging process...[/bold cyan]")
    
    with console.status("[bold cyan]📊 Loading data from Excel...[/bold cyan]"):
        df, lines, new_sub_times = load_and_flatten_data(_8_1_AUDIO_TASK)
    console.print("[bold green]✅ Data loaded successfully[/bold green]")
    
    with console.status("[bold cyan]🔍 Getting audio file list...[/bold cyan]"):
        audios = get_audio_files(df)
    console.print(f"[bold green]✅ Found {len(audios)} audio segments[/bold green]")
    
    with console.status("[bold cyan]📝 Generating subtitle file...[/bold cyan]"):
        create_srt_subtitle()
    
    if not any(os.path.isfile(path) for path in audios):
        raise FileNotFoundError("No dubbed audio segments were generated")
    
    console.print("[bold cyan]🔄 Starting audio merge process...[/bold cyan]")
    merged_audio = merge_audio_segments(audios, new_sub_times)
    
    with console.status("[bold cyan]💾 Exporting final audio file...[/bold cyan]"):
        merged_audio.export(DUB_VOCAL_FILE, format="mp3", parameters=["-ar", "16000", "-b:a", "64k"])
    console.print(f"[bold green]✅ Audio file successfully merged![/bold green]")
    console.print(f"[bold green]📁 Output file: {DUB_VOCAL_FILE}[/bold green]")

if __name__ == "__main__":
    merge_full_audio()

import os
from core.utils.dub_schedule import RATE, frames, schedule
from core.utils.task_literals import parse_task_literal
import time
import shutil
import subprocess
from typing import Tuple

import pandas as pd
import soundfile as sf
from rich.console import Console
from rich.progress import Progress
from concurrent.futures import ThreadPoolExecutor, as_completed

from core.utils import *
from core.utils.models import *
from core.asr_backend.audio_preprocess import get_audio_duration
from core.tts_backend.tts_main import tts_main

console = Console()

TEMP_FILE_TEMPLATE = f"{_AUDIO_TMP_DIR}/{{}}_temp.wav"
OUTPUT_FILE_TEMPLATE = f"{_AUDIO_SEGS_DIR}/{{}}.wav"
TRUNCATED_LOG = _10_DUB_TRUNCATED
WARMUP_SIZE = 5

def parse_df_srt_time(time_str: str) -> float:
    """Convert SRT time format to seconds"""
    hours, minutes, seconds = time_str.strip().split(':')
    seconds, milliseconds = seconds.split('.')
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(milliseconds) / 1000

def adjust_audio_speed(input_file: str, output_file: str, speed_factor: float) -> None:
    """Adjust audio speed and handle edge cases"""
    # If the speed factor is 1, directly copy the file
    if speed_factor == 1.0:
        shutil.copy2(input_file, output_file)
        return
        
    atempo = speed_factor
    cmd = ['ffmpeg', '-nostdin', '-i', input_file, '-filter:a', f'atempo={atempo}', '-y', output_file]
    max_retries = 2
    for attempt in range(max_retries):
        try:
            subprocess.run(cmd, check=True, stderr=subprocess.PIPE)
            return
        except subprocess.CalledProcessError as e:
            if attempt < max_retries - 1:
                rprint(f"[yellow]⚠️ Audio speed adjustment failed, retrying in 1s ({attempt + 1}/{max_retries})[/yellow]")
                time.sleep(1)
            else:
                rprint(f"[red]❌ Audio speed adjustment failed, max retries reached ({max_retries})[/red]")
                raise e

def _duration(path):
    # Some TTS engines return MP3 data in .wav files. Container duration includes padding.
    try:
        info = sf.info(path)
        if 0 < info.frames < 2**40:
            return info.frames / info.samplerate
    except (OSError, sf.LibsndfileError):
        pass
    return get_audio_duration(path)


def process_row(row: pd.Series, tasks_df: pd.DataFrame) -> Tuple[int, float]:
    """Helper function for processing single row data"""
    number = row['number']
    lines = parse_task_literal(row['lines'])
    real_dur = 0
    for line_index, line in enumerate(lines):
        temp_file = TEMP_FILE_TEMPLATE.format(f"{number}_{line_index}")
        tts_main(line, temp_file, number, tasks_df)
        real_dur += _duration(temp_file)
    return number, real_dur

def generate_tts_audio(tasks_df: pd.DataFrame) -> pd.DataFrame:
    """Generate TTS audio sequentially and calculate actual duration"""
    # pandas 3 rejects fractional durations assigned into an integer column.
    if tasks_df.empty or tasks_df.number.duplicated().any() or not pd.api.types.is_integer_dtype(tasks_df.number):
        raise ValueError("Dubbing tasks require unique integer cue numbers")
    for value in tasks_df.lines:
        lines = parse_task_literal(value)
        if not isinstance(lines, list) or not lines or not all(isinstance(line, str) for line in lines):
            raise ValueError("Missing dubbing lines")
    tasks_df['real_dur'] = 0.0
    rprint("[bold green]🎯 Starting TTS audio generation...[/bold green]")
    
    with Progress() as progress:
        task = progress.add_task("[cyan]🔄 Generating TTS audio...", total=len(tasks_df))
        
        # warm up for first 5 rows
        warmup_size = min(WARMUP_SIZE, len(tasks_df))
        for _, row in tasks_df.head(warmup_size).iterrows():
            try:
                check_cancel()
                number, real_dur = process_row(row, tasks_df)
                tasks_df.loc[tasks_df['number'] == number, 'real_dur'] = real_dur
                progress.advance(task)
            except Exception as e:
                rprint(f"[red]❌ Error in warmup: {str(e)}[/red]")
                raise e
        
        # for gpt_sovits, do not use parallel to avoid mistakes
        max_workers = load_key("max_workers") if load_key("tts_method") != "gpt_sovits" else 1
        # parallel processing for remaining tasks
        if len(tasks_df) > warmup_size:
            remaining_tasks = tasks_df.iloc[warmup_size:].copy()
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [
                    executor.submit(process_row, row, tasks_df.copy())
                    for _, row in remaining_tasks.iterrows()
                ]
                
                try:
                    for future in as_completed(futures):
                        check_cancel()
                        try:
                            number, real_dur = future.result()
                            tasks_df.loc[tasks_df['number'] == number, 'real_dur'] = real_dur
                            progress.advance(task)
                        except Exception as e:
                            rprint(f"[red]❌ Error: {str(e)}[/red]")
                            raise e
                except BaseException:
                    for f in futures:
                        f.cancel()
                    raise

    rprint("[bold green]✨ TTS audio generation completed![/bold green]")
    return tasks_df

def merge_chunks(tasks_df: pd.DataFrame) -> pd.DataFrame:
    """Render complete lines, then schedule the measured outputs without cutting them."""
    if tasks_df.empty or tasks_df.number.duplicated().any():
        raise ValueError("Empty or duplicate dubbing tasks")
    rows = list(tasks_df.itertuples())
    starts = [frames(parse_df_srt_time(r.start_time)) for r in rows]
    ends = [frames(parse_df_srt_time(r.end_time)) for r in rows]
    horizon = ends[-1] + frames(rows[-1].gap)
    deadlines = [end + frames(r.tolerance) for end, r in zip(ends, rows)]
    limits = [float(load_key("speed_factor." + k)) for k in ("min", "accept", "max")]
    sizes = [frames(r.real_dur) for r in rows]
    planned = schedule(starts, deadlines, sizes, horizon, *limits)

    def render(row, speed):
        lengths = []
        for i, _ in enumerate(parse_task_literal(row.lines)):
            check_cancel()
            key = f"{row.number}_{i}"
            path = OUTPUT_FILE_TEMPLATE.format(key)
            adjust_audio_speed(TEMP_FILE_TEMPLATE.format(key), path, speed)
            length = frames(_duration(path))
            if length <= 0:
                raise ValueError(f"Empty rendered audio for cue {key}")
            lengths.append(length)
        return lengths

    rendered = [render(row, speed) for row, (_, speed) in zip(rows, planned)]

    # atempo and sample-rate conversion do not always produce the predicted length.
    actual = [sum(lengths) for lengths in rendered]
    excess = sum(actual) - horizon
    if excess > 0:
        # FFmpeg can overshoot by a few milliseconds. Retry from the originals.
        for i in sorted(range(len(rows)), key=lambda i: actual[i] - sizes[i] / limits[2], reverse=True):
            onset, speed = planned[i]
            if speed >= limits[2]:
                continue
            faster = min(limits[2], speed * actual[i] / max(1, actual[i] - excess - frames(.02)))
            planned[i] = onset, faster
            rendered[i] = render(rows[i], faster)
            excess += sum(rendered[i]) - actual[i]
            actual[i] = sum(rendered[i])
            if excess <= 0:
                break
    if excess > 0:
        raise ValueError("Rendered speech exceeds the video. Shorten the translation or increase speed_factor.max.")
    positions = schedule(starts, deadlines, actual, horizon, 1., 1., 1.)
    times = []
    for (cursor, _), lengths in zip(positions, rendered):
        line_times = []
        for count in lengths:
            line_times.append([cursor / RATE, (cursor + count) / RATE])
            cursor += count
        times.append(line_times)
    tasks_df["new_sub_times"] = times
    tasks_df["speed_factor"] = [float(speed) for _, speed in planned]
    if os.path.exists(TRUNCATED_LOG):
        os.remove(TRUNCATED_LOG)
    return tasks_df


def gen_audio() -> None:
    """Main function: Generate audio and process timeline"""
    rprint("[bold magenta]🚀 Starting audio generation process...[/bold magenta]")
    
    # 🎯 Step1: Create necessary directories
    os.makedirs(_AUDIO_TMP_DIR, exist_ok=True)
    os.makedirs(_AUDIO_SEGS_DIR, exist_ok=True)
    
    # 📝 Step2: Load task file
    tasks_df = pd.read_excel(_8_1_AUDIO_TASK)
    rprint("[green]📊 Loaded task file successfully[/green]")
    
    # 🔊 Step3: Generate TTS audio
    tasks_df = generate_tts_audio(tasks_df)
    
    # 🔄 Step4: Merge audio chunks
    tasks_df = merge_chunks(tasks_df)
    
    # 💾 Step5: Save results
    tasks_df.to_excel(_8_1_AUDIO_TASK, index=False)
    rprint("[bold green]🎉 Audio generation completed successfully![/bold green]")

if __name__ == "__main__":
    gen_audio()
